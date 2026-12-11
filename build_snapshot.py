#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
国家队ETF雷达 · 快照生成器
抓取腾讯行情 + 5分钟K线，计算 20日均额/日内分布/今日曲线/近20日成交额，
注入 index.html 的 BUILTIN_SNAPSHOT（预览面板等拦截外部脚本的也能看数据）。
用法: python3 build_snapshot.py [--push]
"""
import json, re, sys, urllib.request, datetime, os

HERE = os.path.dirname(os.path.abspath(__file__))
HTML = os.path.join(HERE, 'index.html')
ETF_LIST = json.load(open(os.path.join(HERE, 'etf_list.json')))
SHARES_HISTORY = json.load(open(os.path.join(HERE, 'shares_history.json')))

def http(url, gbk=False, timeout=15):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    return data.decode('gbk', 'ignore') if gbk else data.decode('utf-8', 'ignore')

def fetch_quotes():
    tcodes = [('sh' if x['code'].startswith('5') else 'sz') + x['code'] for x in ETF_LIST]
    raw = http('https://qt.gtimg.cn/q=' + ','.join(tcodes), gbk=True)
    out = {}
    for m in re.finditer(r'v_(s[hz])(\d{6})="(.*?)"', raw):
        f = m.group(3).split('~')
        code = m.group(2)
        out[code] = {
            'price': float(f[3]), 'prevClose': float(f[4]), 'pct': float(f[32]),
            'amountYi': float(f[37]) / 1e4, 'outer': float(f[7]), 'inner': float(f[8]),
            'capYi': float(f[45]) if f[45] else 0, 'shares': float(f[72]) if f[72] else 0,
            'ts': f[30], 'date': f[30][:8],
        }
    return out

SLOTS = []
for t in list(range(9*60+35, 11*60+31, 5)) + list(range(13*60+5, 15*60+1, 5)):
    SLOTS.append('%02d:%02d' % (t//60, t%60))

def fetch_m5(code, tcode):
    raw = http('https://ifzq.gtimg.cn/appstock/app/kline/mkline?param=%s,m5,,1200' % tcode)
    bars = json.loads(raw)['data'][tcode]['m5']
    by_day = {}
    for b in bars:
        day, t = b[0][:8], b[0][8:10] + ':' + b[0][10:12]
        vol, mid = float(b[5]), (float(b[1]) + float(b[2])) / 2
        by_day.setdefault(day, []).append((t, vol * 100 * mid))
    today = datetime.datetime.now().strftime('%Y%m%d')
    prev_days = sorted(d for d in by_day if d != today)
    complete = prev_days[-20:]
    avg20 = sum(sum(a for _, a in by_day[d]) for d in complete) / len(complete) / 1e8
    # 日内分布（中位数与15%/85%分位）
    cums = []
    for d in complete:
        arr = by_day[d]; total = sum(a for _, a in arr) or 1
        c = {}; acc = 0; si = 0
        for t, a in arr:
            while si < len(SLOTS) and SLOTS[si] != t: si += 1
            if si >= len(SLOTS): break
            acc += a; c[si] = acc / total; si += 1
        cums.append(c)
    def q(vals, p):
        vals = sorted(vals); return vals[min(len(vals)-1, int(p*len(vals)))]
    shape, lo, hi = [], [], []
    for i in range(len(SLOTS)):
        vs = [c[i] for c in cums if i in c]
        if not vs:
            shape.append(shape[-1] if shape else 0); lo.append(shape[-1]); hi.append(shape[-1])
        else:
            shape.append(q(vs, .5)); lo.append(q(vs, .15)); hi.append(q(vs, .85))
    shape[-1] = 1
    # 今日累计（亿）
    today_cum = [None]*len(SLOTS); acc = 0
    if today in by_day:
        si = 0
        for t, a in by_day[today]:
            while si < len(SLOTS) and SLOTS[si] != t: si += 1
            if si >= len(SLOTS): break
            acc += a; today_cum[si] = acc/1e8; si += 1
    daily20 = [sum(a for _, a in by_day[d])/1e8 for d in prev_days[-20:]]
    return {'avg20': round(avg20,4), 'shape': [round(v,4) for v in shape],
            'lo': [round(v,4) for v in lo], 'hi': [round(v,4) for v in hi],
            'todayCum': [None if v is None else round(v,3) for v in today_cum],
            'daily20': [round(v,3) for v in daily20]}

def main():
    push = '--push' in sys.argv
    print('抓取实时行情...')
    quotes = fetch_quotes()
    print('行情 %d 只' % len(quotes))
    m5 = {}
    for x in ETF_LIST:
        m5[x['code']] = fetch_m5(x['code'], ('sh' if x['code'].startswith('5') else 'sz') + x['code'])
        print('  m5', x['code'], 'ok')
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    snap = {'generated_at': now, 'quotes': quotes, 'm5': m5}
    # 同时更新 shares_history（收盘后当日份额入历史库）
    trade_date = datetime.datetime.now().strftime('%Y%m%d')
    ms = quotes.get(ETF_LIST[0]['code'], {}).get('date', '')
    if ms == trade_date:
        day_map = {}
        for x in ETF_LIST:
            q = quotes.get(x['code'])
            if q and q['shares'] > 0:
                day_map[x['code']] = round(q['shares']/1e8, 4)
        if len(day_map) >= len(ETF_LIST)*0.8 and trade_date not in SHARES_HISTORY:
            SHARES_HISTORY[trade_date] = day_map
            json.dump(SHARES_HISTORY, open(os.path.join(HERE, 'shares_history.json'), 'w'), ensure_ascii=False, separators=(',',':'))
            print('份额历史已追加', trade_date)
    # 注入 HTML
    html = open(HTML).read()
    snap_js = json.dumps(snap, ensure_ascii=False, separators=(',',':'))
    # 占位符为 null（首次注入）或已注入的旧快照 JSON（非贪婪匹配到行内标记后第一个完整 JSON 串结束可能截断，
    # 因此用贪婪但限定到该行：快照 JSON 里不含换行）
    new_html, n = re.subn(r'/\*__BUILTIN_SNAPSHOT__\*/(null|\{.*?\})(?=[\r\n])', '/*__BUILTIN_SNAPSHOT__*/' + snap_js, html, count=1, flags=re.S)
    if n != 1:
        print('未找到注入点！'); sys.exit(1)
    # 自校验：确保注入没有破坏页面关键定义（历史上曾误删 $/CORE/fmt 导致页面卡"计算中"）
    required = ["const $ = id =>", "const CORE = ETF_LIST.filter", "const fmt = (v,d=2)=>",
                "function toast(", "let m5data=null", "let quotes={}"]
    missing = [r for r in required if r not in new_html]
    if missing:
        print('注入后自校验失败，关键定义缺失：', missing); sys.exit(1)
    open(HTML, 'w').write(new_html)
    print('快照已注入 index.html (%s)，大小 %d KB' % (now, len(new_html)//1024))
    if push:
        os.system('cd %s && git add -A && git commit -m "snapshot %s" && for i in 1 2 3 4 5 6 7 8; do git -c http.version=HTTP/1.1 push origin main && break; sleep 5; done' % (HERE, now))

if __name__ == '__main__':
    main()
