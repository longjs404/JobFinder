import 'dart:async';

/// One persistent deadline per device. No polling when clean.
/// The host calls begin/finish for manual and automatic runs alike.
class ChangeSync {
  ChangeSync({
    required this.read,
    required this.write,
    required this.ready,
    required this.minutes,
    required this.run,
    DateTime Function()? now,
  }) : now = now ?? DateTime.now;

  final String? Function(String) read;
  final void Function(String, String) write;
  final bool Function() ready;
  final int Function() minutes;
  final Future<void> Function() run;
  final DateTime Function() now;
  static const key = 'linkhub.sync.changedAt';
  Timer? _timer;
  bool _disposed = false;
  bool _busy = false;
  int _revision = 0;
  int _started = 0;

  int get _stamp => int.tryParse(read(key) ?? '') ?? 0;
  bool get pending => !_disposed && _stamp > 0;

  DateTime? get due {
    if (!pending || !ready()) return null;
    return DateTime.fromMillisecondsSinceEpoch(_stamp)
        .add(Duration(minutes: minutes().clamp(1, 1440)));
  }

  void changed() {
    if (_disposed) return;
    _revision++;
    write(key, now().millisecondsSinceEpoch.toString());
    resume();
  }

  /// Re-read settings on foregrounding, restart, or a preference change.
  void resume({bool unsent = false}) {
    _timer?.cancel();
    _timer = null;
    if (_disposed || _busy) return;
    if (unsent && !pending) {
      changed();
      return;
    }
    final deadline = due;
    if (deadline == null) return;
    final remaining = deadline.difference(now());
    _timer = Timer(remaining.isNegative ? Duration.zero : remaining, () {
      _timer = null;
      if (!_disposed && !_busy && ready() && pending) unawaited(run());
    });
  }

  void begin() {
    _timer?.cancel();
    _timer = null;
    _busy = true;
    _started = _revision;
  }

  void finish(bool success) {
    _busy = false;
    if (_disposed) return;
    if (_revision != _started) {
      resume();
    } else if (success && pending) {
      write(key, '');
    } else if (!success && pending) {
      // Never spin on an overdue failure. Keep the edit for manual retry,
      // the next edit or the next restart after the full delay.
      write(key, now().millisecondsSinceEpoch.toString());
    }
  }

  void dispose() {
    _disposed = true;
    _timer?.cancel();
  }
}
