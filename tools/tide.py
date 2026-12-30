#!/usr/bin/env python3
"""공식 물때(국립해양조사원 조석예보 고·저조, 공공데이터포털)를 받아 index.html의 TIDE 상수를 갱신한다.
- 기본은 구글 Apps Script 중계(tools/weather_proxy.gs, 주소는 index.html의 WXP)로 받는다. 인증키는 중계 쪽에만 있어 여기서는 필요 없다.
  (2026-12-23부터 클라우드에서 apis.data.go.kr 연결이 계속 끊겨 12-28에 바꿈)
- --direct를 붙이면 공공데이터포털에서 바로 받는다. 이때만 인증키(환경변수 KHOA_KEY 또는 --key-file 경로)가 필요하다.
- 장소마다 쓸 예보지점(stn)과 시각 차이(toff, 분)는 SITES에 있다(바다타임 물때표와 비교해 2026-12-04에 맞춤).
- TIDE = {지점코드: [[분(유닉스 분), 조위cm], ...]} 간조만, 오늘-35일 ~ 오늘+75일.
- 없는 날을 받고, 오늘부터 7일은 이미 있어도 다시 받아 그날 값을 통째로 바꾼다. --all이면 앞으로의 모든 날을 다시 받는다.
- 이상한 값(간조 사이 5시간 미만, 세 곳 이상이 똑같은 값)이 있으면 그날을 다시 받아 바꾸고, 그래도 남으면 '확인 필요'로 알린다.
  (2026-12-30: 1/2 05:51 2cm라는 속초 값이 17개 지점에 섞여 71곳 추천이 틀렸음)
- 한꺼번에 여러 개 요청하면 막히므로 하나씩 천천히 받는다(하루 1만 건 한도, 첫 채움 약 3,500건, 그 뒤 하루 수십 건).
사용: python3 tools/tide.py   (끝에 지점별 간조 수·새로 받은 날 수 출력)"""
import datetime, json, os, re, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HTML = os.path.join(HERE, '..', 'index.html')
URL = 'https://apis.data.go.kr/1192136/tideFcstHghLw/GetTideFcstHghLwApiService'
PAST, AHEAD = 35, 75
KST = datetime.timezone(datetime.timedelta(hours=9))


def key():
    if '--key-file' in sys.argv:
        return open(sys.argv[sys.argv.index('--key-file') + 1]).read().strip()
    k = os.environ.get('KHOA_KEY', '').strip()
    if not k:
        sys.exit('KHOA_KEY 없음: 공식 물때를 받지 못했어요(앱은 계산 물때로 대신 보여요)')
    return k


def day_lows(k, code, day):
    q = urllib.parse.urlencode({'serviceKey': k, 'obsCode': code, 'reqDate': day.strftime('%Y%m%d'), 'type': 'json', 'pageNo': 1, 'numOfRows': 10})
    for i in range(4):
        try:
            j = json.loads(urllib.request.urlopen(URL + '?' + q, timeout=30).read())
            items = j['body']['items']['item']
            out = []
            for x in items:
                if str(x['extrSe']) not in ('2', '4'):  # 2·4 = 저조(간조)
                    continue
                t = datetime.datetime.strptime(x['predcDt'], '%Y-%m-%d %H:%M').replace(tzinfo=KST)
                out.append([int(t.timestamp() // 60), round(float(x['predcTdlvVl']))])
            return out
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None


def relay(base, pairs):
    """중계에 [(지점, 날짜)]를 40건씩 물어 {(지점, 날짜): 간조 목록}을 돌려준다. 못 받은 것은 빠진다."""
    got, why, left, bad = {}, {}, list(pairs), 0
    t0 = time.time()
    while left and bad < 4 and time.time() - t0 < (3000 if '--all' in sys.argv else 600):
        part = left[:40]
        ids = {'%s.%s' % (c, d.strftime('%Y%m%d')): (c, d) for c, d in part}
        try:
            j = json.loads(urllib.request.urlopen(base + '?t=' + ';'.join(ids), timeout=60).read())
            t, e = j['t'], j.get('e', {})
        except Exception as x:
            t, e = {}, {i: type(x).__name__ for i in ids}
        for i, v in t.items():
            if i in ids:
                got[ids[i]] = v
        why.update(e)
        rest = [x for x in part if x not in got]
        bad = bad + 1 if len(rest) == len(part) else 0  # 한 건도 못 받은 요청이 4번 이어지면 그만둔다
        left = left[40:] + rest if len(rest) < len(part) else left
        if bad:
            time.sleep(3 * bad)
        elif rest and len(left) == len(rest):  # 남은 것이 계속 안 되는 날뿐이면 한 번 쉬고 다시
            time.sleep(2)
    if left:
        print('못 받은 이유:', sorted({why.get('%s.%s' % (c, d.strftime('%Y%m%d')), '?') for c, d in left}), file=sys.stderr)
    return got


def kday(m):
    return datetime.datetime.fromtimestamp(m * 60, KST).date()


def odd(T, today):
    """다른 지점 값이 섞인 듯한 (지점, 날짜) 목록"""
    same = {}
    for c, v in T.items():
        for x in v:
            same.setdefault(tuple(x), set()).add(c)
    o = {(c, kday(k[0])) for k, cs in same.items() if len(cs) >= 3 for c in cs}
    for c, v in T.items():
        for a, b in zip(v, v[1:]):
            if b[0] - a[0] < 300:
                o |= {(c, kday(a[0])), (c, kday(b[0]))}
    return sorted(x for x in o if x[1] >= today)


def put(v, day, r):
    """그날 값을 통째로 바꾼다(빈 답이면 있던 값을 그대로 둔다)"""
    return sorted([x for x in v if kday(x[0]) != day] + r) if r else v


def main():
    direct = '--direct' in sys.argv
    k = key() if direct else None
    h = open(HTML, encoding='utf-8').read()
    w = re.search(r"const WXP='(https://script\.google\.com/[^']+)'", h)
    if not direct and not w:
        sys.exit('index.html에 중계 주소(WXP)가 없음: 공식 물때를 받지 못했어요')
    stns = sorted(set(re.findall(r"""["']?stn["']?:["'](DT_\d{4})["']""", h)))
    m = re.search(r'^const TIDE=(\{.*\});[^\n]*$', h, re.M)
    T = json.loads(m.group(1)) if m else {}
    today = datetime.datetime.now(KST).date()
    lo = int(datetime.datetime.combine(today - datetime.timedelta(PAST), datetime.time(), KST).timestamp() // 60)
    new = fail = fixed = 0
    again = AHEAD if '--all' in sys.argv else 6
    want = {}
    for code in stns:
        have = {datetime.datetime.fromtimestamp(x[0] * 60, KST).date() for x in T.get(code, [])}
        want[code] = [day for day in (today + datetime.timedelta(d) for d in range(-PAST, AHEAD + 1))
                      if (day not in have or today <= day <= today + datetime.timedelta(again)) and not (day < today and code in T)]  # 지난날은 처음 채울 때만
    got = {} if direct else relay(w.group(1), [(c, d) for c in stns for d in want[c]])
    for code in stns:
        lst = [x for x in T.get(code, []) if x[0] >= lo]
        for day in want[code]:
            if direct and fail <= 30:
                r = day_lows(k, code, day)
                time.sleep(0.15)
            else:
                r = got.get((code, day))
            if r is None:
                fail += 1
                continue
            old = [x for x in lst if kday(x[0]) == day]
            new += not old
            fixed += bool(old and r and old != r)
            lst = put(lst, day, r)
        T[code] = lst
    T = {c: v for c, v in T.items() if c in stns}
    bad = odd(T, today)
    if bad:
        g = {x: day_lows(k, *x) for x in bad} if direct else relay(w.group(1), bad)
        for (c, day), r in g.items():
            n = put(T[c], day, r or [])
            fixed += n != T[c]
            T[c] = n
        bad = [x for x in odd(T, today) if not g.get(x) or [y for y in T[x[0]] if kday(y[0]) == x[1]] != g[x]]
    dump = 'const TIDE=' + json.dumps(T, separators=(',', ':')) + '; // 공식 간조(국립해양조사원 조석예보, tools/tide.py가 갱신)'
    h = h[:m.start()] + dump + h[m.end():] if m else h.replace('const DEFAULTS=', dump + '\nconst DEFAULTS=', 1)
    open(HTML, 'w', encoding='utf-8', newline='').write(h)
    print('공식 물때: 지점', len(T), '/ 새로 받은 날', new, '/ 실패', fail, '/ 고친 날', fixed, '/ 확인 필요', len(bad), *['%s.%s' % (c, d) for c, d in bad[:10]])
    for c in stns:
        v = T.get(c, [])
        print(c, len(v), datetime.datetime.fromtimestamp(v[-1][0] * 60, KST).strftime('%m-%d') if v else '-')


if __name__ == '__main__':
    main()
