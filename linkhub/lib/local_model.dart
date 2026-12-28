/// On-device inference on Android and a loopback-only desktop service on Windows.
/// No tokens or endpoints are read from the shared, possibly synced, inbox.
library;

import 'dart:io';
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
