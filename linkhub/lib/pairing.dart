import 'package:material_ui/material_ui.dart';

Future<bool> confirmPair(BuildContext context,String app,List<String> urls,{bool storage = false,bool extra = false}) async {
  final rows = <String>[];
  for (final text in urls) {
    final u = Uri.tryParse(text);
    if (u == null || !['http','https'].contains(u.scheme) || u.host.isEmpty ||
        u.userInfo.isNotEmpty || u.hasQuery || u.hasFragment || u.port < 1 || u.port > 65535) {
      throw const FormatException('请核对电脑地址与端口号');
    }
    rows.add('${u.host} · 端口 ${u.port}');
  }
  if (storage) rows.add('导入 OSS 存储设置和密钥');
  if (extra) rows.add('还包含其他配置，请核对来源');
  return await showDialog<bool>(context:context,builder:(c)=>AlertDialog(
    title:Text('确认连接 $app'),
    content:SingleChildScrollView(child:Text([...rows, '请核对电脑和网络，确认后才会填写。'].join('\n\n'))),
    actions:[
      TextButton(onPressed:()=>Navigator.pop(c,false),child:const Text('取消')),
      FilledButton(onPressed:()=>Navigator.pop(c,true),child:const Text('确认填写')),
    ],
  )) ?? false;
}
