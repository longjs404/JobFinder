import '../lib/match.dart';

void main() {
  final now = DateTime.utc(2026, 1, 2);
  Row job(
    int id,
    String title, {
    String deadline = '',
    String body = '',
    String kind = 'postdoc',
    String url = '',
    int star = 0,
  }) => {
    'id': id,
    'title': title,
    'source': 'postdoc',
    'url': url.isEmpty ? 'https://example.org/$id' : url,
    'deadline': deadline,
    'description': body,
    'position_type': kind,
    'starred': star,
  };
  final rows = [
    job(
      1,
      'Postdoc in hydrology and machine learning',
      deadline: '2026-01-02',
      url: 'https://example.org/1?utm_campaign=feed',
    ),
    job(2, 'Postdoc in permafrost', deadline: '2026-01-01'),
    job(3, 'Postdoc in hydrology', body: 'remote'),
    job(4, 'PhD student in AI', kind: 'phd'),
    job(5, 'Assistant professor in remote sensing', kind: 'faculty'),
    job(
      6,
      'Postdoc in hydrology and machine learning',
      deadline: '2026-01-02',
      url: 'https://example.org/1',
    ),
    job(7, 'Research fellow', body: 'rainfall and snow', star: 1),
  ];
  Row run(
    String q, {
    String lane = 'postdoc',
    String scope = 'open',
    bool strict = false,
  }) =>
      find(rows, {'lane': lane, 'scope': scope, 'q': q, 'strict': strict}, now);
  void check(bool ok, String reason) {
    if (!ok) throw StateError(reason);
  }

  check(run('')['items'].first['id'] == 1, 'evidence ranking');
  check(
    run('')['duplicates'] == 1 && run('')['expired'] == 1,
    'canonical duplicates, yesterday',
  );
  check(run('水文 AI', strict: true)['total'] == 1, 'multilingual AND');
  check(run('ai')['total'] == 1, 'AI must not match rainfall');
  check(run('水文 -remote')['total'] == 1, 'negative');
  check(run('冻土', scope: 'all')['total'] == 1, 'history');
  check(run('遥感', lane: 'faculty')['total'] == 1, 'teaching');
  check(run('', scope: 'track')['items'].first['id'] == 7, 'follow-up');
  check(run('', scope: 'soon')['total'] == 1, 'today');
  check(date('2026-02-31') == null, 'invalid day');
  print('10 checks passed');
}
