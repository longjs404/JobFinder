/// On-device inference on Android and a loopback-only desktop service on Windows.
/// No tokens or endpoints are read from the shared, possibly synced, inbox.
library;

import 'dart:io';
import 'dart:convert';
import 'package:url_launcher/url_launcher.dart';
export 'on_device.dart' show localClient, localProbe, ensureDesktop;

const localBase = 'http://127.0.0.1:18798/v1';
const localModel = 'linkhub-local';
const localLabel = 'LinkHub 本机模型';

bool get localEnabled {
  if (Platform.isAndroid) return true;
  if (!Platform.isWindows) return false;
  final base = File(Platform.resolvedExecutable).parent.parent.path;
  return File('$base/JobFinder/portable-ai/model.gguf').existsSync() &&
      !File('$base/JobFinder/data/local-ai.off').existsSync();
}

/// Open only an identifier. Private text stays inside its original database.
Future<void> openDesk(String kind, String key) async {
  if (!Platform.isWindows || !['paper','idea','research'].contains(kind)) return;
  final root = File(Platform.resolvedExecutable).parent.parent.path;
  final jf = '$root/JobFinder';
  int port = 8766;
  try {
    final cfg = jsonDecode(File('$jf/data/config.json').readAsStringSync());
    port = int.tryParse(cfg['server']['port'].toString()) ?? 8766;
  } catch (_) {}
  for (var i = 0; i < 40; i++) {
    try {
      final s = await Socket.connect('127.0.0.1',port,timeout:const Duration(milliseconds:350));
      s.destroy();
      break;
    } on SocketException {
      if (i == 0 && File('$jf/.venv/Scripts/pythonw.exe').existsSync()) {
        await Process.start('$jf/.venv/Scripts/pythonw.exe',['$jf/run.py','--no-browser'],
          workingDirectory:jf,mode:ProcessStartMode.detached);
      }
      await Future<void>.delayed(const Duration(milliseconds:250));
    }
  }
  final query = Uri(queryParameters:{kind:key}).query;
  await launchUrl(Uri.parse('http://127.0.0.1:$port/linkhub#$query'),mode:LaunchMode.externalApplication);
}
