import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:longjs_linkhub/linkhub.dart';
import 'package:path/path.dart' as p;

void main() {
  test('one registry, known versions only, replace snapshots', () {
    final root = Directory.systemTemp.createTempSync('link-test-');
    addTearDown(() => root.deleteSync(recursive: true));
    final path = p.join(root.path, 'apps', 'jobfinder.json');
    writeJson(path, {'app': 'jobfinder', 'format': 'linkhub-app', 'version': 2});
    expect(registered(root.path), isEmpty);
    writeJson(path, {'app': 'jobfinder', 'format': 'linkhub-app', 'version': 1});
    expect(registered(root.path).keys, contains('jobfinder'));
    expect(registered(root.path, exclude: 'jobfinder'), isEmpty);
    final plan = p.join(root.path, 'reviewme', 'plan.json');
    writeJson(plan, {'format': 'reviewme-plan', 'version': 1, 'goals': [
      {'id': 'g', 'title': 'Write', 'horizon': 'week'},
    ]});
    expect(readGoals(root.path).single['id'], 'g');
  });
}
