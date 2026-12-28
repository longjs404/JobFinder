import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';
import 'package:llamadart/llamadart.dart';

import 'catalog.dart';

const _base = 'http://127.0.0.1:18798/v1';
const _alias = 'linkhub-local';
IOClient _direct() => IOClient(HttpClient()..findProxy = (_) => 'DIRECT');
Future<void>? _boot;
Future<void> ensureDesktop() => _boot ??= _desktop().whenComplete(() => _boot = null);

Future<void> _desktop() async {
  if (!Platform.isWindows) return;
  final dir = File(Platform.resolvedExecutable).parent.parent.path;
  final base = '$dir/JobFinder';
  if (File('$base/data/local-ai.off').existsSync()) throw const HttpException('模型已暂停，请在 LinkHub 启用');
  final client = _direct();
  try {
    for (int i = 0; i < 36; i++) {
      try {
        final response = await client.get(Uri.parse('$_base/models')).timeout(const Duration(seconds:3));
        if (response.statusCode == 200) {
          final list = jsonDecode(response.body)['data'];
          if (list is List && list.any((m) => m['id'] == _alias)) return;
          throw const HttpException('18798 端口由其他服务使用');
        }
        if (response.statusCode != 503) throw HttpException('本机服务返回 ${response.statusCode}');
      } on http.ClientException {
        if (i == 0) {
          final python = File('$base/.venv/Scripts/pythonw.exe');
          if (!python.existsSync() || !File('$base/portable-ai/model.gguf').existsSync()) {
            throw const HttpException('请保持便携版和 JobFinder 同级，或先启动 LinkHub');
          }
          await Process.start(python.path,['$base/run.py','--no-browser'],workingDirectory:base,mode:ProcessStartMode.detached);
        }
      } on TimeoutException {
        if (i > 2) break;
      }
      await Future<void>.delayed(const Duration(milliseconds:400));
    }
    throw const HttpException('无法连接内置模型，请在 LinkHub 检查端口 18798');
  } finally {client.close();}
}

LlamaEngine? _engine;
String _path = '';
Timer? _idle;
Future<void> _queue = Future.value();
Future<T> _serial<T>(Future<T> Function() task) {
  final next = _queue.then((_) => task());
  _queue = next.then<void>((_) {},onError: (Object _) {});
  return next;
}
Future<void> unloadModel() => _serial(() async {
  _idle?.cancel();
  final old = _engine;
  _engine = null;
  _path = '';
  await old?.dispose();
});

Stream<String> _tokens(Map<String,dynamic> data) {
  late StreamController<String> out;
  bool cancelled = false;
  LlamaEngine? active;
  out = StreamController<String>(onCancel: () {
    cancelled = true;
    active?.cancelGeneration();
  });
  unawaited(_serial<void>(() async {
    try {
      if (cancelled) return;
      _idle?.cancel();
      final dir = await weightDir();
      final v = await selected(dir);
      if (v == null) throw const HttpException('请先在设置的「离线模型」下载或导入一个模型');
      final path = v.path(dir);
      if (_path != path || _engine == null) {
        final old = _engine;
        _engine = null;
        await old?.dispose();
        final threads = (Platform.numberOfProcessors ~/ 2).clamp(2,4);
        _engine = await LlamaEngine.load(LlamaModel(ModelSource.path(path)),
          params:ModelParams(contextSize:4096,device:ComputeDevice.cpu,numberOfThreads:threads,numberOfThreadsBatch:threads));
        _path = path;
      }
      if (cancelled) return;
      active = _engine!;
      final messages = <LlamaChatMessage>[];
      for (final row in data['messages'] as List) {
        final role = switch (row['role']) {
          'system' => LlamaChatRole.system,
          'assistant' => LlamaChatRole.assistant,
          _ => LlamaChatRole.user,
        };
        messages.add(LlamaChatMessage.fromText(role:role,text:row['content'].toString()));
      }
      if (data['response_format']?['type'] == 'json_object') {
        messages.insert(0,LlamaChatMessage.fromText(role:LlamaChatRole.system,text:'Respond only with a valid JSON object.'));
      }
      final max = ((data['max_tokens'] as num?)?.toInt() ?? 768).clamp(1,2048);
      await for (final chunk in _engine!.create(messages,
        params:GenerationParams(maxTokens:max,temp:(data['temperature'] as num?)?.toDouble() ?? 0.3,topK:20,topP:0.85,penalty:1.05),
        enableThinking:false)) {
        if (cancelled) break;
        if (chunk.text.isNotEmpty) out.add(chunk.text);
      }
    } catch (e) {
      if (!cancelled) out.addError(http.ClientException('手机本地推理失败 · $e'));
    } finally {
      active = null;
      _idle = Timer(const Duration(minutes:2), () => unawaited(unloadModel()));
      unawaited(out.close());
    }
  }));
  return out.stream;
}

Stream<List<int>> _sse(Map<String,dynamic> data) async* {
  await for (final s in _tokens(data)) {
    final msg = jsonEncode({'choices':[{'index':0,'delta':{'content':s}}]});
    yield utf8.encode('data: $msg\n\n');
  }
  yield utf8.encode('data: [DONE]\n\n');
}

class _Local extends http.BaseClient {
  final _delegate = Platform.isWindows ? _direct() : null;
  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    if (request.url.toString() != '$_base/chat/completions' && request.url.toString() != '$_base/models') {
      throw http.ClientException('本机模型仅支持本机对话');
    }
    if (Platform.isWindows) {
      await ensureDesktop();
      request.followRedirects = false;
      return _delegate!.send(request);
    }
    if (!Platform.isAndroid) throw http.ClientException('仅支持 Android 和 Windows');
    http.StreamedResponse json(Object body) => http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(body))),200,headers:{'content-type':'application/json; charset=utf-8'});
    if (request.method == 'GET') return json({'data':[{'id':_alias}]});
    final data = jsonDecode(await request.finalize().bytesToString()) as Map<String,dynamic>;
    if (data['stream'] == true) return http.StreamedResponse(_sse(data),200,headers:{'content-type':'text/event-stream'});
    final answer = await _tokens(data).join();
    return json({'choices':[{'message':{'role':'assistant','content':answer},'finish_reason':'stop'}]});
  }

  @override
  void close() { _delegate?.close(); super.close(); }
}
http.Client localClient() => _Local();

Future<String> localProbe() async {
  final c = localClient();
  try {
    final r = await c.post(Uri.parse('$_base/chat/completions'),headers:{'Content-Type':'application/json'},
      body:jsonEncode({'model':_alias,'messages':[{'role':'user','content':'Reply OK'}],'max_tokens':8,'temperature':0.0})).timeout(const Duration(seconds:120));
    if (r.statusCode != 200) throw HttpException('模型返回 ${r.statusCode}');
    final text = jsonDecode(utf8.decode(r.bodyBytes))['choices'][0]['message']['content'];
    if (text is! String || text.trim().isEmpty) throw const HttpException('模型没有返回文字');
    return '测试通过 · ${text.trim()}';
  } finally { c.close(); }
}
