import 'dart:async';
import 'dart:io';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';
import 'linkhub.dart';
import 'local_model.dart' show openDesk;

/// A single read-only goal strip. ReviewMe passes its own planner, including on mobile.
class PlanFrame extends StatefulWidget {
  const PlanFrame({super.key, required this.child, this.root = '', this.goals,
    this.onOpen, this.compact = false});
  final Widget child;
  final String root;
  final List<Map<String, dynamic>>? goals;
  final ValueChanged<String>? onOpen;
  final bool compact;
  @override
  State<PlanFrame> createState() => _PlanFrameState();
}

class _PlanFrameState extends State<PlanFrame> {
  static const groups = [
    ('短期', '本周 · 本月', ['week', 'month']),
    ('中期', '本年', ['year']),
    ('长期', '三至十年', ['3y', '5y', '10y']),
  ];
  Timer? timer;
  List<Map<String, dynamic>> rows = [];
  late bool folded = widget.compact;
  String stage = '';

  @override
  void initState() {
    super.initState();
    refresh();
    if (Platform.isWindows) {
      timer = Timer.periodic(const Duration(minutes: 1), (_) {
        if (mounted) setState(refresh);
      });
    }
  }

  void refresh() {
    rows = Platform.isWindows && widget.goals == null ? readGoals(widget.root) : [];
    if (Platform.isWindows) {
      final root = widget.root.isEmpty ? directory() : widget.root;
      final data = readJson('$root/research/focus.json');
      stage = data?['phase'] is String ? data!['phase'] as String : '';
    }
  }

  @override
  void didUpdateWidget(PlanFrame oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.root != widget.root) refresh();
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  Future<void> open(String id) async {
    if (widget.onOpen != null) {
      widget.onOpen!(id);
      return;
    }
    final uri = Uri(scheme: 'reviewme', host: 'goal', queryParameters: {'id': id});
    try {
      if (await launchUrl(uri)) return;
    } catch (_) {}
    if (mounted) {
      ScaffoldMessenger.maybeOf(context)?.showSnackBar(
        const SnackBar(content: Text('请打开 ReviewMe 查看目标')));
    }
  }

  Widget tile(int index, List<Map<String, dynamic>> all, bool narrow) {
    final (name, range, periods) = groups[index];
    final matches = all.where((g) => periods.contains(g['horizon'])).toList();
    final goal = matches.firstOrNull;
    final v = goal?['progress'];
    final fraction = v is num && v.isFinite ? v.clamp(0, 1).toDouble() : 0.0;
    final color = Theme.of(context).brightness == Brightness.dark
        ? const Color(0xff7ce3cf) : const Color(0xff11685e);
    final title = goal?['title'] as String? ?? '暂无目标';
    return Expanded(child: InkWell(
      onTap: goal == null && widget.onOpen == null ? null : () {
        if (matches.length <= 1) {
          unawaited(open(goal?['id'] as String? ?? ''));
          return;
        }
        showDialog<void>(context: context, builder: (ctx) => SimpleDialog(
          title: Text('$name规划 · $range'),
          children: [for (final g in matches) SimpleDialogOption(
            onPressed: () { Navigator.pop(ctx); unawaited(open(g['id'] as String)); },
            child: Text(g['title'] as String),
          )],
        ));
      },
      child: Padding(padding: EdgeInsets.symmetric(horizontal: narrow ? 5 : 14, vertical: 6),
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text([name, if (!narrow) range, if (goal != null) '${(fraction*100).round()}%',
              if (matches.length > 1) '+${matches.length-1}'].join('  '),
              maxLines: 1, overflow: TextOverflow.ellipsis,
              style: TextStyle(color: color, fontSize: 12, fontWeight: FontWeight.w700)),
            Tooltip(message: title, child: Text(title, maxLines: 1, overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w500))),
            const SizedBox(height: 4),
            LinearProgressIndicator(value: fraction, color: color, minHeight: 3),
          ],
        ),
      ),
    ));
  }

  @override
  Widget build(BuildContext context) {
    final all = widget.goals ?? rows;
    final size = MediaQuery.sizeOf(context);
    final show = (all.isNotEmpty || widget.goals != null) && size.height >= 450 &&
        MediaQuery.viewInsetsOf(context).bottom == 0;
    return Column(children: [
      if (show) Material(color: Theme.of(context).colorScheme.surfaceContainerLow,
        child: SafeArea(bottom: false, child: Row(children: [
          if (folded) const Expanded(child: Padding(padding: EdgeInsets.only(left: 16),
            child: Text('我的规划  ·  短期   中期   长期')))
          else for (var i = 0; i < 3; i++) tile(i, all, size.width < 720),
          if (Platform.isWindows && size.width >= 660)
            TextButton(onPressed: () => openDesk('research','focus'),
              child: Text(stage.isEmpty ? '科研进度' : '$stage · 科研进度')),
          IconButton(tooltip: folded ? '展开规划' : '收起规划',
            icon: Icon(folded ? Icons.expand_more : Icons.expand_less),
            onPressed: () => setState(() => folded = !folded)),
        ]))),
      Expanded(key: const ValueKey("linkhub-body"), child: widget.child),
    ]);
  }
}
