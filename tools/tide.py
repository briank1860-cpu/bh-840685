#!/usr/bin/env python3
"""공식 물때(국립해양조사원 조석예보 고·저조, 공공데이터포털)를 받아 index.html의 TIDE 상수를 갱신한다.
- 인증키는 저장소에 두지 않는다. 환경변수 KHOA_KEY 또는 --key-file 경로로 받는다.
- 장소마다 쓸 예보지점(stn)과 시각 차이(toff, 분)는 SITES에 있다(바다타임 물때표와 비교해 2026-12-04에 맞춤).
- TIDE = {지점코드: [[분(유닉스 분), 조위cm], ...]} 간조만, 오늘-35일 ~ 오늘+75일. 이미 받은 날은 다시 받지 않는다.
- 한꺼번에 여러 개 요청하면 막히므로 하나씩 천천히 받는다(하루 1만 건 한도, 첫 채움 약 3,500건, 그 뒤 하루 수십 건).
사용: KHOA_KEY=... python3 tools/tide.py   (끝에 지점별 간조 수·새로 받은 날 수 출력)"""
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


def main():
    k = key()
    h = open(HTML, encoding='utf-8').read()
    stns = sorted(set(re.findall(r"""["']?stn["']?:["'](DT_\d{4})["']""", h)))
    m = re.search(r'^const TIDE=(\{.*\});[^\n]*$', h, re.M)
    T = json.loads(m.group(1)) if m else {}
    today = datetime.datetime.now(KST).date()
    lo = int(datetime.datetime.combine(today - datetime.timedelta(PAST), datetime.time(), KST).timestamp() // 60)
    new = fail = 0
    for code in stns:
        have = {datetime.datetime.fromtimestamp(x[0] * 60, KST).date() for x in T.get(code, [])}
        lst = [x for x in T.get(code, []) if x[0] >= lo]
        for d in range(-PAST, AHEAD + 1):
            day = today + datetime.timedelta(d)
            if day in have or (d < 0 and code in T):  # 지난날은 처음 채울 때만
                continue
            r = day_lows(k, code, day)
            time.sleep(0.15)
            if r is None:
                fail += 1
                if fail > 30:
                    break
                continue
            lst += r; new += 1
        T[code] = sorted({x[0]: x for x in lst}.values())
    T = {c: v for c, v in T.items() if c in stns}
    dump = 'const TIDE=' + json.dumps(T, separators=(',', ':')) + '; // 공식 간조(국립해양조사원 조석예보, tools/tide.py가 갱신)'
    h = h[:m.start()] + dump + h[m.end():] if m else h.replace('const DEFAULTS=', dump + '\nconst DEFAULTS=', 1)
    open(HTML, 'w', encoding='utf-8', newline='').write(h)
    print('공식 물때: 지점', len(T), '/ 새로 받은 날', new, '/ 실패', fail)
    for c in stns:
        v = T.get(c, [])
        print(c, len(v), datetime.datetime.fromtimestamp(v[-1][0] * 60, KST).strftime('%m-%d') if v else '-')


if __name__ == '__main__':
    main()
