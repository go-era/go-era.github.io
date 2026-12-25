#!/usr/bin/env python3
"""Refresh a self-contained AI-era leaderboard. python update.py [index.html]"""
import argparse, base64, calendar, gzip, json, os, re, sys, tempfile, time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from urllib.request import Request, urlopen
from lxml import html
from sync_names import block, encoded, build_catalog, load_sources, LANGUAGES, ID

HERE = Path(__file__).resolve().parent
TAIPEI = timezone(timedelta(hours=8))
ANCHOR = date(2019,8,27)
CLUBS = {'cn','kr','tw','nihon','kansai'}
def check(ok, err):
    if not ok:
        raise ValueError(err)

def starts(end):
    def first(n):
        y=end.year-n
        d=min(end.day,calendar.monthrange(y,end.month)[1])
        return date(y,end.month,d)+timedelta(days=1)
    return max(ANCHOR,first(10)),first(3)

def get(path):
    url='https://www.goratings.org/'+path
    for attempt in range(3):
        try:
            req=Request(url,headers={'User-Agent':'Go-Era-Rankings/1.1 (daily results check)'})
            with urlopen(req, timeout=38) as res:
                check(urlsplit(res.geturl()).hostname in ('www.goratings.org','goratings.org'),'網域異常')
                raw=res.read(10000001)
            check(len(raw)<10000001 and b'</html>' in raw.lower(),'來源頁面不完整')
            return raw
        except (OSError,ValueError) as exc:
            if attempt==2:
                raise RuntimeError('下載失敗 '+url+' '+str(exc)) from exc
            time.sleep(3*(attempt+1))

def root(raw):
    check(b'</html>' in raw.lower(),'HTML 不完整')
    return html.fromstring(raw.decode('utf8'))

def identity(link):
    v=unquote(urlsplit(link).path.split('/')[-1])
    check(v.endswith('.html') and ID.fullmatch(v[:-5]),'棋手編號有誤')
    return v[:-5]

def ranking(raw):
    tree=root(raw)
    days=[s for s in tree.xpath('//table[1]//td/text()') if re.fullmatch(r'\d{4}-\d\d-\d\d',s)]
    check(len(days)==1,'無法確認來源日期')
    players=[]
    for row in tree.xpath('//table[2]//tr[td]')[:300]:
        r,n,g,flag,elo=row.xpath('td')
        key=identity(n.xpath('a/@href')[0])
        reg=flag.xpath('img/@alt')[0].split()[0].lower()
        score=int(elo.text)
        check(int(r.text)==len(players)+1 and 2000<=score<=5000 and (not players or score<=players[-1][2]),'排名順序或等級分異常')
        players.append((key,n.text_content().strip(),score,reg))
    check(len({p[0] for p in players})==300,'前 300 名不全或編號重複')
    return date.fromisoformat(days[0]),players


# These affiliations were checked against the Nihon Ki-in, KBA and Chinese
# Weiqi Association directories. Flags alone do not determine membership.
LEGEND_CLUBS = {
    '98':'nihon', '158':'nihon', '193':'nihon', '50':'nihon',
    '149':'kr', '5':'kr', '11':'cn', '135':'cn', '208':'cn',
}

def history_tables(folder, end):
    """Read the official annual podiums, keyed by stable player ID, not name."""
    from sync_names import valid_name
    annual, translations = {}, {}
    for lang in LANGUAGES:
        tree = root((folder/('h'+lang+'.html')).read_bytes())
        check(tree.get('lang') == lang, '歷史榜語言異常')
        table, names = {}, {}
        for row in tree.xpath('//table[1]//tr[td]'):
            day, *cells = row.xpath('td')
            when = date.fromisoformat(day.text_content().strip())
            check(len(cells)==3 and when not in table, '歷史榜日期或欄位異常')
            if when > end:
                continue
            keys = []
            for cell in cells:
                k = identity(cell.xpath('a/@href')[0])
                name = cell.text_content().strip()
                check(valid_name(name) and k not in keys, '歷史榜姓名或編號異常')
                names[k] = name
                keys.append(k)
            table[when] = keys
        # A new year may begin before the first new annual table is posted.
        check(date(end.year-1,1,1) <= max(table,default=date.min) and
              all(date(y,1,1) in table for y in range(1980,end.year)), '年度前三紀錄不完整')
        if lang == 'zh':
            annual = table
        check(table == annual, '各語言歷史前三不一致')
        translations[lang] = names
    return annual, translations

def remember_top3(store, end, rank):
    # Daily top-three evidence is never removed when a player leaves the list.
    seen = store.setdefault('observedTop3', {})
    for pos, (key,*_) in enumerate(rank[:3],1):
        if key not in seen or pos < seen[key][0]:
            seen[key] = [pos,end.isoformat()]

def eligible_legends(annual, seen, rank, end):
    best = {}
    def add(k,position,d,annual_entry):
        if d <= end and (k not in best or (position,d.isoformat()) < tuple(best[k][:2])):
            best[k] = [position,d.isoformat(),annual_entry]
    for day, keys in sorted(annual.items()):
        for pos, k in enumerate(keys,1):
            add(k,pos,day,True)
    for k,(pos,day) in seen.items():
        check(ID.fullmatch(k) and pos in (1,2,3), '歷史前三編號或名次異常')
        add(k,pos,date.fromisoformat(day),False)
    for p in rank[:100]:
        best.pop(p[0],None)
    return best

def current_positions(raw):
    # Include active players below #300. A missing ID has no current rank or Elo.
    rows = root(raw).xpath('//table[2]//tr[td]')
    result = {}
    for i,row in enumerate(rows,1):
        pos, name, _, flag, elo = row.xpath('td')
        k = identity(name.xpath('a/@href')[0])
        check(int(pos.text)==i and k not in result, '現榜名次或編號異常')
        result[k] = (i,int(elo.text),flag.xpath('img/@alt')[0].split()[0].lower())
    check(len(result)>=300,'現榜資料不完整')
    return result

def legend_games(path, name, target, begin, end, backfill=False):
    tree = root(path.read_bytes())
    check(' '.join(tree.xpath('//title/text()')).strip()==name,'傳奇棋手頁姓名不符 '+name)
    total = int(tree.xpath('//table[1]//td/text()')[2])
    rows = tree.xpath('//table[2]//tr[td]')
    check(abs(total-len(rows))<=1 and (rows or not total),'傳奇棋手頁資料不完整 '+name)
    all_games, pairs = 0, defaultdict(list)
    for row in rows:
        day, _, color, result, opp, *_ = row.xpath('td')
        played = date.fromisoformat(day.text.strip())
        check(backfill or played<=end,'傳奇棋手對局日期晚於榜單')
        if played<begin or played>end:
            continue
        all_games += 1
        j = target.get(identity(opp.xpath('a/@href')[0]))
        if j is None:
            continue
        check(color.text in ('执黑','执白') and result.text in ('胜','负'),'傳奇棋手對局格式錯誤')
        pairs[j].append([int(played.strftime('%y%m%d')), 2*int(result.text=='胜')+int(color.text=='执黑')])
    return all_games, [[j, sorted(gs,reverse=True)] for j,gs in sorted(pairs.items())]

def legend_snapshot(store, folder, rank, begin, end, names, duels, overrides, backfill=False):
    annual, langs = history_tables(folder,end)
    remember_top3(store,end,rank)
    best = eligible_legends(annual,store['observedTop3'],rank,end)
    positions = current_positions((folder/'zh.html').read_bytes())
    target = {p[0]:i for i,p in enumerate(rank[:300],1)}
    check(len(target)==300 and all(positions[k][0]==i for k,i in target.items()),'本期名單與現榜不一致')
    # Annual pages also contain all four translations for delisted players.
    index = build_catalog([], langs, {k:names[k] for k in langs['zh'] if k in names})
    snapshots = []
    for k in sorted(best):
        labels = names.get(k) if k in positions else index.get(k) or names.get(k)
        check(labels and labels[5], '歷史姓名缺失 '+k)
        pos,elo,flag = positions.get(k,(None,None,None))
        club = LEGEND_CLUBS.get(k,'pending')
        known = store['registry'].get(k)
        if known:
            club = known[0] if not flag or known[1]==flag else 'pending'
        if k in overrides:
            fix = overrides[k]
            check(fix.get('club') in CLUBS and fix.get('region'),'請核對棋院 '+k)
            club = fix['club'] if not flag or fix['region']==flag else 'pending'
        total,pairs = legend_games(folder/'data'/(k+'.html'),labels[5],target,begin,end,backfill)
        if pos and pos<=300:
            reverse = {i:sorted(([d,3-v] for d,v in gs),reverse=True) for i,j,gs in duels if j==pos}
            check(reverse=={j:gs for j,gs in pairs if j<=100},'百強與傳奇棋手對局不符 '+k)
        snapshots.append(dict(id=k,names=labels,club=club,world=pos,elo=elo,
                              evidence=best[k],total=total,pairs=pairs))
    return snapshots

def download(folder, store=None):
    folder.mkdir(parents=True,exist_ok=True)
    for k in LANGUAGES:
        (folder/(k+'.html')).write_bytes(get(k+'/'))
        (folder/('h'+k+'.html')).write_bytes(get(k+'/history/'))
    first=ranking((folder/'zh.html').read_bytes())
    annual,_ = history_tables(folder,first[0])
    legends = eligible_legends(annual,(store or {}).get('observedTop3',{}),first[1],first[0])
    requested = first[1][:100]+[(k,) for k in sorted(legends)]
    (folder/'data').mkdir(exist_ok=True)
    def save(p):
        key=p[0]
        time.sleep(.45)
        raw=get('zh/players/'+quote(key,safe='')+'.html')
        (folder/'data'/(key+'.html')).write_bytes(raw)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i,_ in enumerate(pool.map(save,requested),1):
            if not i%20: print(f'已取得 {i} / {len(requested)} 位棋手對局',flush=True)
    check(ranking(get('zh/'))==first,'抓取期間來源榜單變動，請稍後重試')
    return first[0]

def matches(folder,rank,begin,end):
    by_id={p[0]:i for i,p in enumerate(rank,1)}
    pairs=defaultdict(list)
    for i,(key,name,_,_) in enumerate(rank[:100],1):
        tree=root((folder/'data'/(key+'.html')).read_bytes())
        check(' '.join(tree.xpath('//title/text()')).strip()==name,f'棋手姓名與頁面不符 #{i}')
        rows=tree.xpath('//table[2]//tr[td]')
        total=tree.xpath('//table[1]//td/text()')
        check(len(total)>=3 and abs(int(total[2])-len(rows))<=1 and rows,f'棋手 #{i} 對局頁不完整')
        latest=None
        for row in rows:
            day,elo,color,result,opp,*_=row.xpath('td')
            played=date.fromisoformat(day.text.strip())
            if latest is None: latest=played
            check(played<=end,f'棋手 #{i} 對局日期晚於榜單')
            if played<begin:continue
            j=by_id.get(identity(opp.xpath('a/@href')[0]))
            if not j:continue
            check(i!=j and result.text in ('胜','负') and color.text in ('执黑','执白'),f'棋手 #{i} 對局格式異常')
            pairs[i,j].append([int(played.strftime('%y%m%d')),2*int(result.text=='胜')+int(color.text=='执黑')])
    for (i,j),gs in pairs.items():
        gs.sort(reverse=True)
        if j<=100:
            check(gs==sorted(([d,3-v] for d,v in pairs.get((j,i),[])),reverse=True),f'雙方記載不符 #{i} / #{j}')
    return [[i,j,g] for (i,j),g in sorted(pairs.items()) if i<j]

def stamp(now):
    return now.astimezone(TAIPEI).isoformat(timespec='seconds')

def pack(current, people, duels, names):
    scoped={p[2]:names[p[2]] for p in people}
    body=encoded([people,duels,scoped]).encode('utf-8')
    return {'info':current.copy(),'data':base64.b64encode(gzip.compress(body,6,mtime=0)).decode('ascii')}

def seal_month(store, now, people, duels, names):
    today=now.astimezone(TAIPEI).date()
    code=today.strftime('%Y-%m')
    if today.day!=1 or code in store['months']:return False
    frame=pack(store['latest'],people,duels,names)
    frame['saved']=stamp(now)
    store['months'][code]=frame
    return True

def choose_clubs(rank,registry,overrides,previous):
    flags,alerts,entrants=[],[],[]
    prev100={p[2] for p in previous[:100]}
    prev300={p[2] for p in previous}
    for j,(key,cn,elo,region) in enumerate(rank,1):
        if key in overrides:
            row=overrides[key]
            check(row.get('club') in CLUBS and row.get('region'), '請檢查歸屬修訂 '+key)
            registry[key]=[row['club'],row['region']]
        known=registry.get(key)
        if known and known[1]==region:
            club=known[0]
        else:
            club='pending'
            alerts.append([j,key,region,'changed' if known else 'new'])
        if key not in prev300 or (j<=100 and key not in prev100):
            entrants.append([j,key])
        flags.append(club)
    return flags,alerts,entrants

def getblock(text,name):
    return json.loads(block(text,name)[1])

def changeblock(text,name,data):
    hit=block(text,name)
    return text[:hit.start(1)]+encoded(data)+text[hit.end(1):]

def audit(people,duels,bounds,old):
    start,end,recent=[int(d.strftime('%y%m%d')) for d in bounds]
    N=[0]*100
    games=0
    for i,j,g in duels:
        check(1<=i<=100 and i<j<=300 and g and all(start<=d<=end and v in (0,1,2,3) for d,v in g),'對局超出範圍')
        games+=len(g)
        n=len(g);w=sum(v>1 for d,v in g)
        if n<2 or (n==2 and w==1):continue
        if j>100 and g[0][0]<recent and n<5 and max(w,n-w)<3:continue
        N[i-1]+=1
        if j<=100:N[j-1]+=1
    last=sum(len(r[2]) for r in old)
    check(games>=last*.8 and games<=last*1.35 and sum(v>=20 for v in N)>=50, '有效對局量大幅改變，保留上一版待核對')
    check(len(people)==300 and len(set(p[2] for p in people))==300,'名單異常')
    return games,sum(v>=20 for v in N),sum(v for v in N if v>=20)

def refresh(text, folder, now, overrides=None, repo=None):
    store=getblock(text,'eraLibrary')
    check(store['version']==1,'請取得新版工具')
    previous,old_duels=getblock(text,'payload')
    old_names=getblock(text,'nameIndex')
    prev=store['latest']
    end,rank=ranking((folder/'zh.html').read_bytes())
    check(prev['end']<=end.isoformat()<=now.astimezone(TAIPEI).date().isoformat(),'榜單倒退或來源日期在未來')
    begin,recent=starts(end)
    sources=load_sources(folder)
    check(all(sources['zh'].get(k)==name for k,name,elo,reg in rank),'中文姓名與榜單不符')
    clubs,alerts,entrants=choose_clubs(rank,store['registry'],overrides or {},previous)
    name_rows=[[old_names[k][0] if k in old_names and old_names[k][5]==name else '',name,k,elo,clubs[i]] for i,(k,name,elo,reg) in enumerate(rank)]
    names=build_catalog(name_rows,sources,old_names)
    people=[[names[p[2]][0],*p[1:]] for p in name_rows]
    duels=matches(folder,rank,begin,end)
    metrics=audit(people,duels,(begin,end,recent),old_duels)
    legends=legend_snapshot(store,folder,rank,begin,end,names,duels,overrides or {})
    changed=(prev.get('legends')!=legends or prev['begin']!=begin.isoformat() or prev['end']!=end.isoformat() or previous!=people or old_duels!=duels or
             any(old_names.get(p[2])!=names[p[2]] for p in people))
    if end.isoformat()==prev['end']:
        current={p[2]:i for i,p in enumerate(people,1)}
        entrants=sorted([[current[k],k] for k in set(p[1] for p in prev['entrants']+entrants) if k in current])
    info={'begin':begin.isoformat(),'end':end.isoformat(),'recent':recent.isoformat(),
          'checked':stamp(now),'updated':stamp(now) if changed else prev['updated'],
          'alerts':alerts,'entrants':entrants,'legends':legends}
    store['latest']=info
    if repo:
        check(re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo),'專案名稱異常')
        store['actions']='https://github.com/'+repo+'/actions/workflows/daily.yml'
    month=seal_month(store,now,people,duels,names)
    report=[f"來源 {end}，統計自 {begin}，近三年自 {recent}。",
            f"台灣時間 {stamp(now)}，"+('已更新榜單。' if changed else '榜單無變動，已更新核對時間。'),
            '共 %d 盤，至少 20 位合格對手者 %d 人，共 %d 筆合格記錄。'%metrics]
    report.append(f'傳奇棋手 {len(legends)} 人，獨立統計對本期前三百的成績。')
    for item in legends:
        if item['club']=='pending':
            report.append("傳奇棋手待確認棋院 "+item['names'][0]+" (ID "+item['id']+")")
    if month:report.append('已封存本月 1 日榜單。')
    if now.astimezone(TAIPEI).date()-end>timedelta(days=2):
        report.append('提醒：來源日期已落後超過兩天，請留意更新狀態。')
    for pos,k in entrants:
        report.append(f'新進榜 #{pos} {names[k][0]} (ID {k})')
    for pos,k,region,reason in alerts:
        report.append(f'待確認棋院 #{pos} {names[k][0]} (ID {k})，來源旗標 {region}。')
    text=changeblock(text,'payload',[people,duels])
    text=changeblock(text,'nameIndex',names)
    text=changeblock(text,'eraLibrary',store)
    check(getblock(text,'payload')==[people,duels] and getblock(text,'eraLibrary')==store,'寫入核對失敗')
    return text,'\n'.join(report)

def write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        f.write(data.encode('utf8'))
    try:
        tmp.chmod(0o644)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

def main():
    ap=argparse.ArgumentParser(description='取得最新榜單，核對對局並封存每月 1 日版本。')
    ap.add_argument('page',type=Path,nargs='?',default=HERE/'public/index.html')
    ap.add_argument('--output',type=Path)
    ap.add_argument('--source-dir',type=Path,help='已下載的四語榜單、h語言代碼.html 歷史榜及 data/ 百強和傳奇棋手頁')
    ap.add_argument('--clubs',type=Path,default=HERE/'affiliations.json')
    ap.add_argument('--repo',help='GitHub 的 owner/repo，用於開發者頁手動更新連結')
    args=ap.parse_args()
    original=args.page.read_bytes().decode('utf8')
    overrides=json.loads(args.clubs.read_text(encoding='utf8'))
    with tempfile.TemporaryDirectory() as temp:
        folder=args.source_dir or Path(temp)
        if not args.source_dir:download(folder,getblock(original,'eraLibrary'))
        updated,report=refresh(original,folder,datetime.now(TAIPEI),overrides,args.repo)
    target=args.output or args.page
    check(args.page.read_bytes()==original.encode('utf8'),'來源檔在更新時已變動，請再試')
    write(target,updated)
    print(report)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf8') as f:
            f.write('## Go Ratings\n\n'+''.join('    '+line+'\n' for line in report.splitlines()))
    print('已驗證並寫入',target)

if __name__=='__main__':
    try:main()
    except Exception as e:
        sys.exit('更新未完成，未替換現有榜單。'+str(e))
