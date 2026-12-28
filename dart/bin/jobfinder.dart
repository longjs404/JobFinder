import 'dart:convert';
import 'dart:ffi';
import 'dart:io';
import 'package:sqlite3/open.dart';
import 'package:sqlite3/sqlite3.dart';
import '../lib/match.dart';

Future<void> main(List<String> args) async {
  final base = File(Platform.resolvedExecutable).parent;
  if (args.isEmpty) {
    await Process.start(
      '${base.path}/.venv/Scripts/pythonw.exe',
      ['${base.path}/run.py'],
      workingDirectory: base.path,
      mode: ProcessStartMode.detached,
    );
    return;
  }
  if (args.length != 2 || args.first != '--search') {
    exitCode = 2;
    return;
  }
  try {
    if (Platform.isWindows) {
      open.overrideFor(
        OperatingSystem.windows,
        () => DynamicLibrary.open(
          '${Platform.environment["SystemRoot"]}/System32/winsqlite3.dll',
        ),
      );
    }
    final req =
        jsonDecode(await stdin.transform(utf8.decoder).join())
            as Map<String, dynamic>;
    final db = sqlite3.open(args[1], mode: OpenMode.readOnly);
    try {
      db.execute('PRAGMA query_only=ON');
      db.execute('PRAGMA busy_timeout=4000');
      final rows = <Map<String, dynamic>>[];
      const cols =
          "id,title,url,org_name,deadline,status,notes,substr(description,1,4000) AS description";
      for (final r in db.select(
        "SELECT $cols,position_type,relevance,deadline_kind,city,country,is_closed,starred,first_seen,summary_zh FROM jobs",
      )) {
        rows.add({...r, 'source': 'postdoc'});
      }
      if (req['lane'] == 'other' || req['scope'] == 'track') {
        for (final r in db.select(
          "SELECT $cols,location,work_type,salary,created FROM opportunities",
        )) {
          rows.add({...r, 'source': 'other'});
        }
      }
      final result = find(rows, req, DateTime.now());
      stdout.add(utf8.encode(jsonEncode(result)));
    } finally {
      db.dispose();
    }
  } catch (e) {
    stderr.writeln(e.runtimeType);
    exitCode = 1;
  }
}
