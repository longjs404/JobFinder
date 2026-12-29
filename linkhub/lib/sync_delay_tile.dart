import 'package:material_ui/material_ui.dart';

/// Shared per-device policy editor. No writes while the user types.
class SyncDelayTile extends StatelessWidget {
  const SyncDelayTile({
    super.key,
    required this.enabled,
    required this.minutes,
    required this.onChanged,
  });

  final bool enabled;
  final int minutes;
  final void Function(bool, int) onChanged;

  Future<void> _edit(BuildContext context) async {
    final form = GlobalKey<FormState>();
    var value = minutes;
    final result = await showDialog<int>(
      context: context,
      builder: (dialog) {
        void save() {
          if (form.currentState!.validate()) Navigator.pop(dialog, value);
        }
        return AlertDialog(
          title: const Text('修改后等待多久同步'),
          content: Form(
            key: form,
            child: TextFormField(
              initialValue: minutes.toString(),
              autofocus: true,
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(
                labelText: '等待时间（分钟）',
                helperText: '1 至 1440 分钟，默认 30 分钟',
              ),
              onFieldSubmitted: (_) => save(),
              validator: (text) {
                final n = int.tryParse(text?.trim() ?? '');
                if (n == null || n < 1 || n > 1440) return '请输入 1 至 1440 的整数';
                value = n;
                return null;
              },
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dialog), child: const Text('取消')),
            FilledButton(onPressed: save, child: const Text('确定')),
          ],
        );
      },
    );
    if (result != null && context.mounted) onChanged(true, result);
  }

  @override
  Widget build(BuildContext context) => Column(
    mainAxisSize: MainAxisSize.min,
    children: [
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('修改后自动同步'),
        subtitle: Text(enabled
            ? '仅本机有改动时同步。只想接收其他设备的更新，请点「立即同步」。'
            : '仅手动同步，改动会保存在本机。'),
        value: enabled,
        onChanged: (v) => onChanged(v, minutes),
      ),
      if (enabled)
        ListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('等待时间'),
          subtitle: const Text('从最后一次修改算起，连续编辑合并为一次同步。'),
          trailing: TextButton(onPressed: () => _edit(context), child: Text('$minutes 分钟')),
          onTap: () => _edit(context),
        ),
    ],
  );
}
