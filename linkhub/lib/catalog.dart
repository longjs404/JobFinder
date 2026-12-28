import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

const seeds = <String, (String, int, String)>{
  '0.5': ('9217f5db79a29953eb74d5343926648285ec7e67', 491400032, '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'),
  '1.5': ('91cad51170dc346986eccefdc2dd33a9da36ead9', 1117320736, '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e'),
  '3': ('7dabda4d13d513e3e842b20f0d435c732f172cbe', 2104932768, '626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d'),
};

class Weight {
  final String id, revision, digest;
  final int size;
  Weight(this.id, this.revision, this.size, this.digest) {
    if (!seeds.containsKey(id) || !RegExp(r'^[0-9a-f]{40}$').hasMatch(revision) ||
        !RegExp(r'^[0-9a-f]{64}$').hasMatch(digest) || size < 100000000 || size > 4000000000) {
      throw const FormatException('不支持的模型版本');
    }
  }
  factory Weight.builtin(String id) {
    final m = seeds[id]!;
    return Weight(id,m.$1,m.$2,m.$3);
  }
  String get repo => 'Qwen/Qwen2.5-${id}B-Instruct-GGUF';
  String get name => 'qwen2.5-${id}b-instruct-q4_k_m.gguf';
  String get title => 'Qwen2.5 ${id}B';
  String get label => '$title · ${(size / 1000000000).toStringAsFixed(2)} GB';
  String path(Directory dir) => '${dir.path}/$digest.gguf';
  Future<Weight> latest() async {
    final r = await http.get(Uri.https('huggingface.co','/api/models/$repo',{'blobs':'true'})).timeout(const Duration(seconds: 15));
    if (r.statusCode != 200) throw const HttpException('暂时无法检查更新');
    final obj = jsonDecode(utf8.decode(r.bodyBytes));
    final f = (obj['siblings'] as List).firstWhere((m) => m['rfilename'] == name);
    return Weight(id,obj['sha'],f['size'],f['lfs']['sha256']);
  }
  Map<String,dynamic> toJson() => {'id':id,'revision':revision,'size':size,'digest':digest};
  factory Weight.decode(dynamic m) => Weight(m['id'],m['revision'],m['size'],m['digest']);
}

Future<Directory> weightDir() async {
  final base = await getApplicationSupportDirectory();
  return Directory('${base.path}/device-gguf').create(recursive:true);
}

Future<Map<String,Weight>> installed(Directory dir) async {
  final result = <String,Weight>{};
  for (final id in seeds.keys) {
    final meta = File('${dir.path}/$id.json');
    try {
      if (!await meta.exists()) continue;
      final v = Weight.decode(jsonDecode(await meta.readAsString()));
      if (v.id == id && await File(v.path(dir)).length() == v.size) result[id] = v;
    } catch (_) { /* an interrupted installation stays inactive */ }
  }
  return result;
}

Future<void> atomicText(String path, String s) async {
  final tmp = File('$path.new');
  await tmp.writeAsString(s,flush:true);
  await tmp.rename(path);
}

Future<Weight?> selected(Directory dir) async {
  final options = await installed(dir);
  final pref = File('${dir.path}/selected');
  if (await pref.exists()) {
    final choice = options[(await pref.readAsString()).trim()];
    if (choice != null) return choice;
  }
  return options.isEmpty ? null : options.values.first;
}

Future<void> obtain(Directory dir, Weight v, http.Client client, void Function(double) progress, {File? from}) async {
  final finalPath = v.path(dir);
  final partial = File('$finalPath.part');
  int offset = await partial.exists() ? await partial.length() : 0;
  if (offset > v.size || from != null) offset = 0;
  if (offset != v.size) {
    Stream<List<int>> body;
    if (from != null) {
      if (await from.length() != v.size) throw const FormatException('文件与所选模型大小不符');
      body = from.openRead();
    } else {
      final req = http.Request('GET',Uri.https('huggingface.co','/${v.repo}/resolve/${v.revision}/${v.name}'));
      if (offset > 0) req.headers['Range'] = 'bytes=$offset-';
      final response = await client.send(req).timeout(const Duration(seconds:60));
      if (response.statusCode == 200) {
        offset = 0;
      } else if (response.statusCode != 206 || !(response.headers['content-range'] ?? '').startsWith('bytes $offset-')) {
        throw HttpException('下载失败（${response.statusCode}），可改用导入');
      }
      body = response.stream;
    }
    final out = await partial.open(mode: offset > 0 ? FileMode.append : FileMode.write);
    int last = -1;
    try {
      await for (final bytes in body.timeout(const Duration(seconds:90))) {
        offset += bytes.length;
        if (offset > v.size) throw const FormatException('文件长度不符');
        await out.writeFrom(bytes);
        final value = offset * 100 ~/ v.size;
        if (value != last) {last = value; progress(value / 100);}
      }
    } finally {await out.close();}
  }
  if (await partial.length() != v.size) throw const FormatException('下载未完成，下次将继续');
  if ((await sha256.bind(partial.openRead()).first).toString() != v.digest) {
    await partial.delete();
    throw const FormatException('校验失败，原模型仍可用');
  }
  await partial.rename(finalPath);
  await atomicText('${dir.path}/${v.id}.json',jsonEncode(v));
}
