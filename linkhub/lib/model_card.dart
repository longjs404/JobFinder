import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import 'catalog.dart';
import 'on_device.dart';

class ModelCard extends StatefulWidget {
  const ModelCard({super.key});
  @override
  State<ModelCard> createState() => _Models();
}

class _Models extends State<ModelCard> {
  final choices = {for(final id in seeds.keys) id:Weight.builtin(id)};
  Map<String,Weight> local = {};
  String? chosen;
  String status = '';
  bool busy = false;
  double? progress;
  http.Client? transfer;

  @override
  void initState(){
    super.initState();
    if (Platform.isAndroid) _refresh();
  }
  Future<void> _refresh() async {
    final d = await weightDir();
    final all = await installed(d);
    final v = await selected(d);
    if (mounted) setState(() {
      local = all;
      chosen = v?.id;
      for (final entry in all.entries) {
        if (choices[entry.key]?.digest == Weight.builtin(entry.key).digest) choices[entry.key] = entry.value;
      }
    });
  }

  Future<void> run(Future<String> Function() job) async {
    if (busy) return;
    setState((){busy = true; status = '正在处理…'; progress = null;});
    String feedback;
    try {
      feedback = await job();
      if (mounted && Platform.isAndroid) await _refresh();
    } catch (e) { feedback = e is FileSystemException ? '请检查剩余空间和文件权限' : e.toString().split('https://').first; }
    finally {transfer?.close(); transfer = null;}
    if (mounted) setState((){busy = false; status = feedback; progress = null;});
  }

  Future<String> install(Weight v,{bool pick = false}) async {
    File? file;
    if (pick) {
      final r = await FilePicker.pickFiles();
      if (r.isEmpty) return '未选择文件';
      final path = r.single.path;
      if (path == null) return '未选择文件';
      file = File(path);
    }
    if (!mounted) return '';
    final dir = await weightDir();
    final c = transfer = http.Client();
    await obtain(dir,v,c,(p) {
      if (mounted) setState((){progress = p; status = p >= 1 ? '校验模型…' : '正在准备 ${v.title} · ${(p*100).round()}%';});
    },from:file);
    await unloadModel();
    await atomicText('${dir.path}/selected',v.id);
    return '已启用 ${v.title}，可断网使用';
  }

  Future<String> switchTo(Weight v) async {
    await unloadModel();
    final d = await weightDir();
    await atomicText('${d.path}/selected',v.id);
    return '已切换至 ${v.title}';
  }

  Future<String> check() async {
    await Future.wait(seeds.keys.map((k) async {choices[k] = await Weight.builtin(k).latest();}));
    return '已检查官方版本，模型只在点击下载时传输。';
  }

  @override
  void dispose() {
    transfer?.close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!Platform.isWindows && !Platform.isAndroid) return const SizedBox.shrink();
    final phone = Platform.isAndroid;
    return Card(child:Padding(padding:const EdgeInsets.all(14),child:Column(
      crossAxisAlignment:CrossAxisAlignment.stretch,children:[
        Text(phone ? '离线模型 · 手机本机' : '离线模型 · LinkHub',style:Theme.of(context).textTheme.titleMedium),
        const SizedBox(height:6),
        Text(phone ? (chosen == null ? '先下载或导入一款模型。建议从 0.5B 开始，下载请使用 Wi-Fi。' : '当前 · ${local[chosen]?.label}，在手机内直接运行。') :
          '未配置 API 时默认使用电脑上的共享模型。Ollama 和 LM Studio 是独立的可选服务。'),
        if (phone) for (final v in choices.values) ...[
          const Divider(),
          Text(v.label),
          Wrap(spacing:8,children:[
            if (local[v.id]?.digest != v.digest)
              TextButton(onPressed:busy ? null : ()=>run(()=>install(v)),child:Text(local.containsKey(v.id) ? '更新并启用' : '下载并启用')),
            if (local.containsKey(v.id)) TextButton(onPressed:busy || v.id == chosen ? null : ()=>run(()=>switchTo(v)),child:Text(v.id == chosen ? '已启用' : '切换')),
            if (local[v.id]?.digest != v.digest) TextButton(onPressed:busy ? null : ()=>run(()=>install(v,pick:true)),child:const Text('导入 GGUF')),
          ]),
          if (!local.containsKey(v.id)) Text(v.name,style:Theme.of(context).textTheme.bodySmall),
        ],
        if (busy) LinearProgressIndicator(value:progress),
        if (status.isNotEmpty) Text(status),
        Wrap(spacing:8,children:[
          OutlinedButton(onPressed:busy || (phone && chosen == null) ? null : ()=>run(localProbe),child:const Text('测试本机模型')),
          if (phone) TextButton(onPressed:busy ? null : ()=>run(check),child:const Text('检查模型更新'))
          else TextButton(onPressed:busy ? null : ()=>run(() async {
            try { await ensureDesktop(); } catch (_) {}
            final ok = await launchUrl(Uri.parse('http://127.0.0.1:8766/linkhub#network'),mode:LaunchMode.externalApplication);
            return ok ? '请在 LinkHub 切换、下载或更新模型' : '请打开同级 LinkHub 文件夹';
          }),child:const Text('管理模型')),
          if (phone && busy && transfer != null) TextButton(onPressed:()=>transfer?.close(),child:const Text('暂停下载')),
        ]),
    ])));
  }
}
