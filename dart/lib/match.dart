// Date-only deadlines, positive and negative phrases, field-aware ranking.
// Same source is tested with synthetic rows and compiled into the native worker.
typedef Row = Map<String, dynamic>;
String str(Object? s) => (s ?? '').toString().trim();
String norm(Object? s) =>
    str(s).toLowerCase().replaceAll(RegExp(r'[-_–—/·,.:;，、：\s]+'), ' ').trim();
String iso(DateTime d) => d.toIso8601String().substring(0, 10);
DateTime? date(String raw) {
  if (raw.length < 10) return null;
  final key = raw.substring(0, 10);
  final d = DateTime.tryParse('${key}T00:00:00Z');
  return d != null && iso(d) == key ? d : null;
}

const dictionary = <String, List<String>>{
  '水文': [
    'hydrology',
    'hydrologic',
    'hydrological',
    'hydrometeorology',
    'hydroclimate',
    '水文学',
    '水文',
  ],
  '冻土': [
    'permafrost',
    'frozen ground',
    'seasonally frozen',
    'freeze thaw',
    '冻土',
    '冻融',
  ],
  '陆面': ['land surface', 'land atmosphere', 'terrestrial water', '陆面'],
  '遥感': ['remote sensing', 'satellite hydrology', 'earth observation', '遥感'],
  '水资源': ['water resources', 'water systems', 'water security', '水资源'],
  '人工智能': [
    'ai',
    'ml',
    'machine learning',
    'deep learning',
    'artificial intelligence',
    '机器学习',
    '深度学习',
    '人工智能',
  ],
  '水文建模': [
    'rainfall runoff',
    'runoff modelling',
    'runoff modeling',
    'streamflow',
    'hydrologic modeling',
    'hydrological modelling',
    '径流',
    '水文建模',
  ],
  '可微建模': ['differentiable', 'dpl', 'physics informed', '可微分', '可微建模', '物理约束'],
  '冰冻圈': [
    'cryosphere',
    'cryospheric',
    'snowmelt',
    'glacier',
    '积雪',
    '冰川',
    '冰冻圈',
  ],
  '气象': [
    'meteorology',
    'meteorological',
    'climate extremes',
    'precipitation',
    '气象',
    '降水',
  ],
  '编程': ['python', 'programming', '编程'],
  '数据分析': ['data analysis', 'data science', '数据分析', '数据科学'],
  '教学': ['teaching', 'tutoring', 'teaching assistant', '教学', '授课', '辅导'],
};
final post = RegExp(
  r'(\bpost\s*doc(?:toral|torate|s|toral scholar)?\b|\bresearch fellow\b|博士后|博后)',
);
final faculty = RegExp(
  r'\b(professor|lecturer|tenure track|faculty)\b|教职|讲师|教授|青年教师',
);
final student = RegExp(
  r'\b(phd student|phd position|doctoral student|phd candidate|phd scholarship|ph d position)\b|博士招生|博士生招',
);
final side = RegExp(r'part time|freelanc|contract|consult|remote|兼职|咨询|远程|外包');
bool has(String text, String phrase) {
  if (phrase.isEmpty) return false;
  if (RegExp(r'^[a-z0-9 ]+$').hasMatch(phrase))
    return (' $text ').contains(' $phrase ');
  return text.contains(phrase);
}

List<String> expand(String q) {
  final term = norm(q);
  for (final e in dictionary.entries) {
    if (e.key == term || e.value.contains(term))
      return {e.key, ...e.value}.toList();
  }
  return [term];
}

class Filter {
  final List<List<String>> positive = [];
  final List<String> negative = [];
  Filter(String input) {
    for (final m in RegExp(
      r'(-?)(?:"([^"]+)"|([^\s，,]+))',
    ).allMatches(input).take(20)) {
      final q = m[2] ?? m[3]!;
      if (m[1] == '-') {
        negative.add(norm(q));
      } else if (m[2] != null) {
        positive.add([norm(q)]);
      } else {
        positive.add(
          q
              .split('|')
              .where((x) => x.isNotEmpty)
              .expand(expand)
              .toSet()
              .toList(),
        );
      }
    }
  }
  String remote(String lane, String place) {
    final terms = [
      if (lane == 'postdoc')
        '("postdoctoral" OR "postdoc" OR "research fellow" OR 博士后)',
      if (lane == 'faculty')
        '("assistant professor" OR "tenure track" OR 讲师 OR 教职)',
      if (positive.isEmpty && lane != 'other')
        '(hydrology OR hydrometeorology OR "land surface" OR permafrost)',
      for (final group in positive.take(4))
        '(${group.take(4).map((s) => '"$s"').join(" OR ")})',
      if (place.isNotEmpty) '"${norm(place)}"',
      for (final term in negative.take(4)) '-"$term"',
    ];
    return terms.join(' ');
  }
}

String canonical(Row r) {
  final url = Uri.tryParse(str(r['url']));
  if (url == null || url.host.isEmpty) return '${r["source"]}-${r["id"]}';
  final params = Map.of(url.queryParameters)
    ..removeWhere(
      (k, _) =>
          k.toLowerCase().startsWith('utm_') ||
          ['gclid', 'fbclid', 'trk'].contains(k.toLowerCase()),
    );
  final keys = params.keys.toList()..sort();
  return '${url.host.toLowerCase()}${url.path.replaceAll(RegExp(r'/+$'), '')}?${keys.map((k) => '$k=${params[k]}').join('&')}';
}

const tracking = {
  'interested',
  'applying',
  'applied',
  'interview',
  'offer',
  'contacted',
  'shortlist',
};
Row find(List<Row> entries, Row req, DateTime clock) {
  final today = date(iso(clock))!;
  final q = Filter(str(req['q'])),
      lane = str(req['lane']),
      scope = str(req['scope']),
      place = norm(req['place']);
  final seen = <String, Row>{};
  int expired = 0, dup = 0, unverified = 0;
  for (final r in entries) {
    final title = norm(r['title']);
    final isWork = r['source'] == 'other';
    final text = norm(
      '$title ${r['org_name']} ${r['description']} ${r['notes']}',
    );
    final tracked = tracking.contains(r['status']) || r['starred'] == 1;
    if (scope == 'track' && !tracked) continue;
    final isPost = post.hasMatch(title) || r['position_type'] == 'postdoc';
    final isFaculty =
        faculty.hasMatch(title) || r['position_type'] == 'faculty';
    if (scope != 'track') {
      if (lane == 'postdoc' &&
          (!isPost ||
              isWork ||
              (student.hasMatch(title) && !post.hasMatch(title))))
        continue;
      if (lane == 'faculty' && (!isFaculty || isWork)) continue;
      if (lane == 'other' &&
          !isWork &&
          (isPost ||
              isFaculty ||
              r['position_type'] == 'phd' ||
              student.hasMatch(title)))
        continue;
      if (scope != 'all' &&
          (r['status'] == 'ignored' || r['status'] == 'rejected'))
        continue;
    }
    final location = norm(
      '${r['country'] ?? ''} ${r['location'] ?? ''} ${r['org_name'] ?? ''} ${r['city'] ?? ''}',
    );
    if (place.isNotEmpty && !location.contains(place)) continue;
    if (q.negative.any((t) => has(text, t))) continue;
    final hits = <String>[];
    var rank = 0;
    for (final group in q.positive) {
      if (!group.any((x) => has(text, x))) continue;
      rank += group.any((x) => has(title, x)) ? 28 : 12;
      if (group.isNotEmpty) hits.add(group.first);
    }
    if (q.positive.isNotEmpty &&
        (hits.isEmpty ||
            (req['strict'] == true && hits.length != q.positive.length)))
      continue;
    final due = date(str(r['deadline']));
    final days = due?.difference(today).inDays;
    final closed = (days != null && days < 0) || r['is_closed'] == 1;
    if (closed && !{'all', 'track'}.contains(scope)) {
      expired++;
      continue;
    }
    if (scope == 'soon' && (days == null || days > 30)) continue;
    if (scope == 'remote' &&
        !RegExp(r'remote|work from home|远程|居家').hasMatch(text))
      continue;
    if (scope == 'star' && r['starred'] != 1 && r['status'] != 'interested')
      continue;
    if (due == null && r['deadline_kind'] != 'rolling') unverified++;
    final why = <String>[];
    if (hits.isNotEmpty) why.add('命中 ${hits.join(" / ")}');
    if (lane != 'other') {
      int fields = 0;
      bool ai = false;
      for (final pair in dictionary.entries.take(10)) {
        if (pair.value.any((s) => has(text, s))) {
          final head = pair.value.any((s) => has(title, s));
          final tech = ['人工智能', '可微建模'].contains(pair.key);
          if (tech) {
            ai = true;
          } else {
            fields++;
          }
          rank += head ? 16 : 6;
          if (why.length < 5) why.add('${pair.key}${head ? " · 标题" : ""}');
        }
      }
      if (fields > 0 && ai) {
        rank += 22;
        why.insert(0, 'AI × 地学');
      }
      if (r['relevance'] == 'core') rank += 10;
      if (fields == 0 && r['relevance'] == 'excluded') rank -= 35;
      if (isPost && lane == 'postdoc') rank += 12;
    } else {
      if (side.hasMatch(text)) {
        rank += 14;
        why.add('灵活岗位');
      }
      if (isWork) rank += 20;
    }
    if (tracked) {
      rank += 25;
      why.insert(0, '已跟进');
    }
    if (days != null && days >= 0 && days <= 14) {
      rank += 10;
      why.add('近期截止');
    }
    if (closed) rank -= 120;
    final when = (r['first_seen'] ?? r['created'] ?? 0) as num;
    if (when > 0 && clock.millisecondsSinceEpoch / 1000 - when < 7 * 86400)
      rank += 5;
    final item = <String, dynamic>{
      for (final key in [
        'id',
        'source',
        'url',
        'title',
        'org_name',
        'country',
        'city',
        'location',
        'deadline',
        'deadline_kind',
        'status',
        'starred',
        'notes',
        'work_type',
        'salary',
        'position_type',
      ])
        key: r[key],
      'days': days,
      'closed': closed,
      'rank': rank,
      'why': why,
      'seen': when,
      'excerpt': str(r['summary_zh']).isNotEmpty
          ? str(r['summary_zh'])
          : str(
              r['description'],
            ).replaceAll(RegExp(r'\s+'), ' ').split('').take(170).join(),
    };
    final key = canonical(r);
    final existing = seen[key];
    if (existing != null) {
      dup++;
      if (existing['rank'] >= rank) continue;
    }
    seen[key] = item;
  }
  final rows = seen.values.toList()
    ..sort((a, b) {
      if (req['sort'] == 'date') {
        final diff = (a['days'] ?? 100000).compareTo(b['days'] ?? 100000);
        if (diff != 0) return diff;
      }
      if (req['sort'] != 'new') {
        final score = b['rank'].compareTo(a['rank']);
        if (score != 0) return score;
      }
      return b['seen'].compareTo(a['seen']);
    });
  final offset = ((req['page'] as num?)?.toInt() ?? 0).clamp(0, 100000) * 25;
  return {
    'total': rows.length,
    'items': rows.skip(offset).take(25).toList(),
    'expired': expired,
    'duplicates': dup,
    'unverified': unverified,
    'query': q.remote(lane, place),
  };
}
