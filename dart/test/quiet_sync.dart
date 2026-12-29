import 'dart:async';

import '../../linkhub/lib/change_sync.dart';

Future<void> main() async {
  final state = <String, String>{};
  var now = DateTime.utc(2026);
  var minutes = 30;
  var enabled = true;
  var calls = 0;
  late ChangeSync sync;
  ChangeSync create() => ChangeSync(
    read: (k) => state[k],
    write: (k, v) => state[k] = v,
    ready: () => enabled,
    minutes: () => minutes,
    now: () => now,
    run: () async {
      calls++;
      sync.begin();
      sync.finish(true);
    },
  );
  Future<void> tick() => Future<void>.delayed(const Duration(milliseconds: 20));
  void check(bool ok) {
    if (!ok) throw StateError('calls=$calls, pending=$state, now=$now');
  }

  sync = create();
  sync.resume();
  await tick();
  check(calls == 0 && sync.due == null);
  sync.changed();
  now = now.add(const Duration(minutes: 29));
  sync.changed();
  check(sync.due!.isAtSameMomentAs(now.add(const Duration(minutes: 30))));
  now = now.add(const Duration(minutes: 12));
  minutes = 10;
  sync.resume();
  await tick();
  check(calls == 1 && !sync.pending);
  sync.changed();
  sync.begin();
  sync.changed();
  sync.finish(true);
  check(sync.pending);
  sync.dispose();
  sync = create();
  enabled = false;
  now = now.add(const Duration(hours: 1));
  sync.resume();
  await tick();
  check(calls == 1 && sync.pending);
  enabled = true;
  sync.resume();
  sync.begin();
  sync.finish(true);
  await tick();
  check(calls == 1 && !sync.pending);
  sync.changed();
  sync.begin();
  sync.finish(false);
  check(sync.pending);
  sync.dispose();
  now = now.add(const Duration(hours: 1));
  sync = create()..resume();
  await tick();
  check(calls == 2 && !sync.pending);
  sync.dispose();
}
