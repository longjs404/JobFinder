import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';
import 'package:material_ui/material_ui.dart';
import 'package:path/path.dart' as path;

final class _Blob extends Struct {
  @Uint32()
  external int size;
  external Pointer<Uint8> ptr;
}

typedef _OpenNative = Int32 Function(Pointer<_Blob>, Pointer<Void>, Pointer<Void>,
    Pointer<Void>, Pointer<Void>, Uint32, Pointer<_Blob>);
typedef _Open = int Function(Pointer<_Blob>, Pointer<Void>, Pointer<Void>,
    Pointer<Void>, Pointer<Void>, int, Pointer<_Blob>);

String _unprotect(Uint8List bytes) {
  final open = DynamicLibrary.open('crypt32.dll')
      .lookupFunction<_OpenNative, _Open>('CryptUnprotectData');
  final free = DynamicLibrary.open('kernel32.dll')
      .lookupFunction<Pointer<Void> Function(Pointer<Void>),
          Pointer<Void> Function(Pointer<Void>)>('LocalFree');
  final input = calloc<_Blob>();
  final output = calloc<_Blob>();
  final data = calloc<Uint8>(bytes.length);
  try {
    input.ref.size = bytes.length;
    input.ref.ptr = data;
    data.asTypedList(bytes.length).setAll(0, bytes);
    if (open(input, nullptr, nullptr, nullptr, nullptr, 1, output) == 0) {
      throw const FormatException('请在 LinkHub 恢复统一账户');
    }
    final plain = output.ref.ptr.asTypedList(output.ref.size);
    try {
      return utf8.decode(plain);
    } finally {
      plain.fillRange(0, plain.length, 0);
      free(output.ref.ptr.cast<Void>());
    }
  } finally {
    calloc.free(data);
    calloc.free(output);
    calloc.free(input);
  }
}

/// Only the portable Windows suite reads the local account. No cloud calls,
/// no copy of the master credential in Flutter preferences or shared inboxes.
class ManagedOss {
  const ManagedOss._(this.config, this.password, this.token, this.port,
      this.minutes, this.mode, this._file, this._bytes);

  final Map<String, String> config;
  final String password;
  final String token;
  final int port;
  final int minutes;
  final String mode;
  final File? _file;
  final Uint8List? _bytes;
  bool get valid => config.isNotEmpty;
  bool automatic(bool local) => mode == 'inherit' ? local : mode == 'auto';

  static ManagedOss? parse(Map<String, dynamic> raw, String app) {
    if (!raw.containsKey('schema')) return null;
    if (raw['schema'] != 'linkhub.account.v1' ||
        !const {'reviewme', 'researchnote', 'hydrospeak'}.contains(app)) {
      throw const FormatException('未知的 LinkHub 同步方案');
    }
    final a = raw['account'] as Map;
    final cfg = <String, String>{
      'endpoint': a['endpoint'] as String,
      'region': a['region'] as String,
      'bucket': a['bucket'] as String,
      'access_key_id': a['key'] as String,
      'access_key_secret': a['secret'] as String,
      'prefix': '$app/',
    };
    final port = raw['port'] as int;
    final minutes = raw['minutes'] as int;
    final mode = raw['auto'] as String;
    final token = raw['token'] as String;
    if (cfg.values.any((s) => s.trim().isEmpty) ||
        !RegExp(r'^oss-[a-z0-9-]+\.aliyuncs\.com$').hasMatch(cfg['endpoint']!) ||
        !RegExp(r'^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$').hasMatch(cfg['bucket']!) ||
        !const {'auto', 'manual', 'inherit'}.contains(mode) ||
        port < 1 || port > 65535 || minutes < 1 || minutes > 1440 ||
        token.isEmpty) {
      throw const FormatException('请在 LinkHub 检查同步配置');
    }
    return ManagedOss._(Map.unmodifiable(cfg),
        (raw['passwords'] as Map)[app] as String? ?? '',
        app == 'hydrospeak' ? token : '', port, minutes, mode, null, null);
  }

  static ManagedOss? load(String app, {File? vault}) {
    if (!Platform.isWindows) return null;
    final file = vault ?? File(path.join(File(Platform.resolvedExecutable).parent.parent.path,
        'JobFinder', 'data', 'linkhub-profiles.dpapi'));
    try {
      if (!file.existsSync()) return null;
      if (file.lengthSync() > 131072) throw const FormatException();
      final data = file.readAsBytesSync();
      final m = parse(jsonDecode(_unprotect(data)) as Map<String, dynamic>, app);
      if (m == null) return null;
      return ManagedOss._(m.config, m.password, m.token, m.port, m.minutes,
          m.mode, file, data);
    } catch (_) {
      return const ManagedOss._({}, '', '', 0, 30, 'manual', null, null);
    }
  }

  bool get current {
    if (!valid) return false;
    final file = _file;
    final old = _bytes;
    if (file == null || old == null) return true;
    try {
      if (file.lengthSync() != old.length) return false;
      final bytes = file.readAsBytesSync();
      if (bytes.length != old.length) return false;
      for (var i = 0; i < old.length; i++) {
        if (old[i] != bytes[i]) return false;
      }
      return true;
    } catch (_) {
      return false;
    }
  }
}

class ManagedSyncPanel extends StatelessWidget {
  const ManagedSyncPanel({super.key, required this.profile, required this.enabled,
    required this.onSync, required this.status});
  final ManagedOss profile;
  final bool enabled;
  final VoidCallback onSync;
  final String status;

  @override
  Widget build(BuildContext context) {
    final ok = profile.current;
    return Card(child: Padding(padding: const EdgeInsets.all(18),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('由 LinkHub 统一管理', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        if (ok) ...[
          Text('${profile.config['bucket']} / ${profile.config['prefix']}'),
          Text(enabled ? '最后修改后 ${profile.minutes} 分钟同步' : '仅手动同步'),
          Text(status),
          const SizedBox(height: 12),
          FilledButton(onPressed: onSync, child: const Text('立即同步')),
        ] else
          const Text('统一账户已变更或无法读取。请在 LinkHub 检查账户后重启本应用，旧配置已暂停。'),
      ])));
  }
}

