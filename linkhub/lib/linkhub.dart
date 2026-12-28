import 'dart:convert';
import 'dart:io';
import 'package:path/path.dart' as p;

const names = {
  'litdesk': 'LitDesk', 'researchnote': 'ResearchNote',
  'hydrospeak': 'HydroSpeak', 'reviewme': 'ReviewMe',
  'interviewmate': 'InterviewMate', 'jobfinder': 'JobFinder',
};
const noteKinds = ['note', 'comparison', 'question', 'action', 'transcript'];
const languageKinds = ['sentence', 'vocab'];
const literatureKinds = ['paper'];
const reviewKinds = ['review_note', 'signal', 'decision', 'task'];
const interviewKinds = ['vocab', 'note', 'comparison'];

String get home => Platform.environment['USERPROFILE'] ??
    Platform.environment['HOME'] ?? Directory.systemTemp.path;

final _setting = readJson(p.join(home, '.longjs-linkhub.json'));

String directory([String local = '']) {
  final env = Platform.environment['LINKHUB_DIR']?.trim() ?? '';
  if (p.isAbsolute(env)) return env;
  final config = _setting;
  final target = config?['directory'];
  if (config?['version'] == 1 && target is String && p.isAbsolute(target)) return target;
  final previous = p.join(home, 'Documents', 'LinkHub');
  if (local.trim().isNotEmpty && !p.equals(local.trim(), previous)) return local.trim();
  if (Platform.isWindows) {
    final parent = File(Platform.resolvedExecutable).parent.parent;
    if (Directory(p.join(parent.path, 'JobFinder')).existsSync() ||
        File(p.join(parent.path, 'LinkHub', 'LinkHub.cmd')).existsSync()) {
      return p.join(parent.path, 'LinkHub');
    }
    return p.join(home, 'Desktop', 'LinkHub');
  }
  return local.trim().isEmpty ? previous : local.trim();
}

Map<String, dynamic>? readJson(String path) {
  try {
    final data = jsonDecode(File(path).readAsStringSync());
    return data is Map<String, dynamic> ? data : null;
  } on FormatException {
    return null;
  } on FileSystemException {
    return null;
  }
}

bool acceptsFormat(Map<String, dynamic>? record, String format) =>
    record != null && record['format'] == format && record['version'] == 1;

void writeJson(String path, Object data) {
  final file = File(path);
  file.parent.createSync(recursive: true);
  final temp = File('$path.$pid.${DateTime.now().microsecondsSinceEpoch}.tmp');
  try {
    temp.writeAsStringSync(jsonEncode(data), flush: true);
    temp.renameSync(path);
  } finally {
    if (temp.existsSync()) temp.deleteSync();
  }
}

List<Map<String, dynamic>> readGoals(String root) {
  if (root.isEmpty) return [];
  final obj = readJson(p.join(root, 'reviewme', 'plan.json'));
  if (!acceptsFormat(obj, 'reviewme-plan')) return [];
  final rows = obj?['goals'];
  if (rows is! List) return [];
  return rows.whereType<Map<String, dynamic>>().where((g) =>
      g['title'] is String && g['id'] is String && g['horizon'] is String).toList();
}

Map<String, Map<String, dynamic>> registered(String root, {String? exclude}) {
  final out = <String, Map<String, dynamic>>{};
  final folder = Directory(p.join(root, 'apps'));
  try {
    for (final file in folder.listSync(followLinks: false).whereType<File>()) {
      if (!file.path.endsWith('.json')) continue;
      final m = readJson(file.path);
      if (m == null || !acceptsFormat(m, 'linkhub-app')) continue;
      final id = m['app'];
      if (id is String && id.isNotEmpty && id != exclude && id == p.basenameWithoutExtension(file.path)) {
        out[id] = m;
      }
    }
  } on FileSystemException {
    // An absent or disconnected directory behaves like an offline peer.
  }
  return out;
}
