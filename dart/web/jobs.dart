import 'dart:convert';
import 'dart:js_interop';
import 'package:web/web.dart' as w;
import '../lib/match.dart' show Row, str, iso;

final doc = w.document;
w.HTMLElement el(String id) => doc.getElementById(id) as w.HTMLElement;
w.HTMLInputElement input(String id) => el(id) as w.HTMLInputElement;
w.HTMLSelectElement select(String id) => el(id) as w.HTMLSelectElement;
w.HTMLButtonElement button(String id) => el(id) as w.HTMLButtonElement;
w.HTMLElement add(
  w.HTMLElement parent,
  String tag, [
  String text = '',
  String cls = '',
]) {
  final node = doc.createElement(tag) as w.HTMLElement;
  node.textContent = text;
  if (cls.isNotEmpty) node.className = cls;
  parent.append(node);
  return node;
}

void listen(
  w.HTMLElement node,
  Future<void> Function() f, [
  String event = 'click',
]) {
  node.addEventListener(
    event,
    ((w.Event e) async {
      e.preventDefault();
      if (node is w.HTMLButtonElement) node.disabled = true;
      try {
        await f();
      } catch (e) {
        el('feedback').textContent = '操作未完成 · $e';
      } finally {
        if (node is w.HTMLButtonElement &&
            node.id != 'prev' &&
            node.id != 'next')
          node.disabled = false;
      }
    }).toJS,
  );
}

Future<dynamic> api(String path, [Row? body]) async {
  final options = w.RequestInit(
    method: body == null ? 'GET' : 'POST',
    headers: w.Headers()
      ..set('Content-Type', 'application/json')
      ..set('X-PF', '1'),
    body: body == null ? null : jsonEncode(body).toJS,
  );
  final r = await w.window.fetch('/api/$path'.toJS, options).toDart;
  final obj = jsonDecode((await r.text().toDart).toDart);
  if (!r.ok) throw Exception(obj['detail'] ?? '服务暂时无法访问');
  return obj;
}

const labels = {'postdoc': '博士后机会', 'other': '其他工作与副业', 'faculty': '高校教职'};
const states = {
  'new': '未跟进',
  'interested': '感兴趣',
  'applying': '准备材料',
  'applied': '已投递',
  'interview': '面试',
  'offer': '录用',
  'rejected': '未录用',
  'ignored': '忽略',
};
String lane = 'postdoc';
int page = 0, seq = 0;
Row filters() => {
  'q': input('q').value,
  'place': input('place').value,
  'scope': select('scope').value,
  'sort': select('sort').value,
  'strict': input('strict').checked,
  'lane': lane,
  'page': page,
};
void card(Row row) {
  final box = add(el('results'), 'article');
  final title = add(box, 'div', '', 'row');
  add(title, 'h3', str(row['title']));
  final day = row['days'];
  add(
    title,
    'span',
    row['closed']
        ? '已截止或关闭'
        : day == null
        ? (row['deadline_kind'] == 'rolling' ? '滚动招聘 · 请核验' : '截止日待核验')
        : day == 0
        ? '今天截止'
        : '${row["deadline"]} · 余 $day 天',
    'deadline',
  );
  add(
    box,
    'p',
    [
      row['org_name'],
      row['city'],
      row['country'],
      row['location'],
      row['salary'],
    ].map(str).where((v) => v.isNotEmpty).toSet().join(' · '),
  );
  final reasons = (row['why'] as List).join('  /  ');
  if (reasons.isNotEmpty) add(box, 'div', reasons, 'why');
  add(box, 'p', str(row['excerpt']));
  if (str(row['notes']).isNotEmpty) add(box, 'p', '备注 · ${row["notes"]}');
  final actions = add(box, 'div', '', 'bar2');
  final url = Uri.tryParse(str(row['url']));
  if (url != null &&
      ['https', 'http'].contains(url.scheme) &&
      url.host.isNotEmpty) {
    final a = add(actions, 'a', '原始公告 ↗', 'btn') as w.HTMLAnchorElement;
    a.href = url.toString();
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
  }
  final id = row['id'], src = row['source'];
  final detail = add(actions, 'a', '详情与笔记', 'btn') as w.HTMLAnchorElement;
  detail.href = src == 'other' ? '/classic#/work' : '/classic#/jobs/$id';
  final picker = add(actions, 'select') as w.HTMLSelectElement;
  picker.setAttribute('aria-label', '申请进度');
  for (final pair in states.entries) {
    final op = add(picker, 'option', pair.value) as w.HTMLOptionElement;
    op.value = pair.key;
  }
  picker.value = str(row['status']);
  listen(picker, () async {
    final v = picker.value;
    try {
      if (src == 'other') {
        await api('work', {...row, 'status': v});
      } else {
        await api('jobs/$id', {'status': v});
      }
      row['status'] = v;
      el('feedback').textContent = '申请进度已保存';
    } catch (_) {
      picker.value = str(row['status']);
      rethrow;
    }
  }, 'change');
  final date = add(actions, 'input') as w.HTMLInputElement;
  date.type = 'date';
  date.setAttribute('aria-label', '跟进日期');
  date.value = iso(
    DateTime.now().add(
      Duration(days: day is int && day >= 0 && day < 7 ? day : 7),
    ),
  );
  listen(add(actions, 'button', '加入复盘待办'), () async {
    if (date.value.isEmpty) throw Exception('请先选择跟进日期');
    await api('share/$src/$id', {
      'target': 'reviewme',
      'kind': 'task',
      'due': date.value,
      'text': '跟进申请 · ${row["title"]}',
    });
    el('feedback').textContent = '已发送到 ReviewMe · ${date.value}';
  });
  listen(add(actions, 'button', '准备面试'), () async {
    await api('share/$src/$id', {
      'target': 'interviewmate',
      'kind': 'note',
      'text': '${row["title"]}\n${row["excerpt"]}',
    });
    el('feedback').textContent = '已发送到 InterviewMate';
  });
}

Future<void> search([int next = 0]) async {
  final version = ++seq;
  page = next;
  el('feedback').textContent = '检索本机数据库…';
  final data = await api('discovery', filters());
  if (version != seq) return;
  final count = data['total'] as int;
  el('total').textContent = '$count 条候选';
  el('feedback').textContent =
      '排除过期或已关闭 ${data["expired"]} 条 · 合并重复 ${data["duplicates"]} 条 · 截止待核验 ${data["unverified"]} 条';
  el('num').textContent =
      '${page + 1} / ${count == 0 ? 1 : (count / 25).ceil()}';
  button('prev').disabled = page == 0;
  button('next').disabled = (page + 1) * 25 >= count;
  input('query').value = data['query'];
  el('results').textContent = '';
  for (final row in data['items']) card(row);
  if (count == 0)
    add(el('results'), 'article', '未找到符合条件的岗位。调整筛选或展开联网检索式，确认后再采集。');
}

Future<void> choose(String id, {bool reset = false}) async {
  lane = id;
  for (final k in labels.keys)
    el(k).setAttribute('aria-current', k == id ? 'page' : 'false');
  el('lane').textContent = labels[id]!;
  el('help').textContent = id == 'other'
      ? '全职、合同、兼职与咨询，独立于博后岗位。'
      : '中英文同义词匹配，可试用 水文、冻土、AI 或 遥感。结果需回到原始公告核实。';
  w.window.localStorage.setItem('jf.last', id);
  final saved = reset
      ? {}
      : jsonDecode(w.window.localStorage.getItem('jf.$id') ?? '{}');
  input('q').value = saved['q'] ?? '';
  input('place').value = saved['place'] ?? '';
  input('strict').checked = saved['strict'] == true;
  select('scope').value = saved['scope'] ?? 'open';
  select('sort').value = saved['sort'] ?? 'match';
  await search();
}

Future<void> main() async {
  for (final id in labels.keys) listen(el(id), () => choose(id));
  listen(el('filters'), () => search(), 'submit');
  for (final name in ['scope', 'sort', 'strict'])
    listen(el(name), () => search(), 'change');
  listen(el('prev'), () => search(page - 1));
  listen(el('next'), () => search(page + 1));
  listen(el('save'), () async {
    w.window.localStorage.setItem('jf.$lane', jsonEncode(filters()));
    el('feedback').textContent = '已在本浏览器记住本类筛选';
  });
  listen(el('clear'), () async {
    w.window.localStorage.removeItem('jf.$lane');
    await choose(lane, reset: true);
  });
  listen(el('send'), () async {
    final query = input('query').value.trim();
    if (query.isEmpty) throw Exception('请填入检索词');
    if (!w.window.confirm('将由已连接的浏览器采集以下岗位：\n$query')) return;
    if (lane == 'other') {
      await api('work/search', {'keywords': query, 'work_type': 'all'});
    } else {
      await api('campaign', {
        'kind': 'search',
        'params': {'query': query},
      });
    }
    el('feedback').textContent = '已提交采集计划，请到采集和队列查看进度。';
  });
  try {
    final data = await api('finder');
    final goals = data['plan']['goals'] as List;
    for (final h in {
      '短期': ['week', 'month'],
      '中期': ['year'],
      '长期': ['3y', '5y', '10y'],
    }.entries) {
      final a = add(el('horizons'), 'article');
      add(a, 'b', h.key);
      final matches = goals
          .where((v) => h.value.contains(v['horizon']))
          .toList();
      add(
        a,
        'div',
        matches.isEmpty ? '在 ReviewMe 设置目标' : str(matches.first['title']),
      );
    }
    final id = w.window.localStorage.getItem('jf.last') ?? data['mode'];
    await choose(labels.containsKey(id) ? id : 'postdoc');
  } catch (e) {
    el('feedback').textContent = '无法读取 · $e';
  }
}
