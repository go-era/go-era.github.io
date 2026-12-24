#!/usr/bin/env python3
"""Index Go Ratings player names by player ID for the five site languages."""
import argparse
import json
import os
import re
import sys
import tempfile
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

LANGUAGES = ('zh', 'en', 'ja', 'ko')
ID = re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9_ .()\-]{0,100}')

def valid_name(name):
    return (isinstance(name, str) and 0 < len(name) <= 120 and
            not re.search(r'[<>\x00-\x1f\x7f]', name))

class Ranking(HTMLParser):
    def __init__(self, lang):
        super().__init__(convert_charrefs=True)
        self.lang, self.seen_lang = lang, None
        self.names = {}
        self.key = None
        self.content = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == 'html':
            self.seen_lang = (attr.get('lang') or '').split('-')[0]
        if tag != 'a':
            return
        url = urlsplit(attr.get('href') or '')
        if url.hostname and url.hostname not in {'goratings.org', 'www.goratings.org'}:
            return
        found = re.search(r'(?:^|/)players/([^/]+)\.html$', url.path)
        if found:
            key = unquote(found[1])
            if not ID.fullmatch(key):
                raise ValueError('棋手編號格式有變，請檢查來源。')
            self.key, self.content = key, []

    def handle_data(self, data):
        if self.key is not None:
            self.content.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.key is not None:
            name = ' '.join(''.join(self.content).split())
            if name:
                if not valid_name(name):
                    raise ValueError('棋手姓名格式有變。')
                if self.key in self.names and self.names[self.key] != name:
                    raise ValueError('同一編號出現不同姓名。')
                self.names[self.key] = name
            self.key = None

def fetch(lang, source_dir=None):
    if source_dir:
        raw = (Path(source_dir) / (lang + '.html')).read_bytes()
    else:
        url = 'https://www.goratings.org/' + lang + '/'
        req = Request(url, headers={'User-Agent':'Go-Era-Rankings/1.0 (player name index)'})
        with urlopen(req, timeout=30) as response:
            if urlsplit(response.geturl()).hostname not in {'goratings.org','www.goratings.org'}:
                raise ValueError('來源網址不符。')
            raw = response.read(8_000_001)
    if len(raw) > 8_000_000 or b'</html>' not in raw.lower():
        raise ValueError(lang + ' 榜單網頁不完整。')
    parser = Ranking(lang)
    parser.feed(raw.decode('utf-8-sig'))
    parser.close()
    if parser.seen_lang != lang or len(parser.names) < 300:
        raise ValueError(lang + ' 榜單語系或筆數異常。')
    return parser.names

def load_sources(source_dir=None):
    sources = {lang:fetch(lang, source_dir) for lang in LANGUAGES}
    ids = set(sources['zh'])
    for lang, data in sources.items():
        if len(ids.intersection(data)) < 0.95 * len(ids):
            raise ValueError(lang + ' 棋手編號重合過低，請確認各榜單。')
    return sources

def convert_chinese():
    try:
        from opencc import OpenCC
        t, s = OpenCC('s2tw'), OpenCC('t2s')
        return t.convert, s.convert
    except (ImportError, OSError):
        return None, None

def build_catalog(people, sources, old=None):
    # 每項依序為繁中、簡中、英文、日文、韓文及來源中文原名。
    old = dict(old or {})
    selected = {str(p[2]):p for p in people}
    if len(selected) != len(people):
        raise ValueError('本期名單出現重複編號。')
    if len(set(selected).intersection(sources['zh'])) < len(selected)*0.85:
        raise ValueError('來源與本期棋手編號相差過大，暫停寫檔。')
    to_trad, to_simp = convert_chinese()
    missing, unconverted = 0, 0
    ids = set(selected).union(*(set(s) for s in sources.values()))
    for key in sorted(ids):
        prev = old.get(key, ['']*6)
        player = selected.get(key)
        zh = sources['zh'].get(key) or prev[5] or (player[1] if player else '') or sources['en'].get(key)
        en, ja, ko = (sources[k].get(key) or prev[j] for j,k in enumerate(LANGUAGES[1:],2))
        zh = zh or ja or ko
        if not zh:
            raise ValueError('無法識別姓名。')
        if not all(key in sources[k] for k in LANGUAGES):
            missing += 1
        if prev[5] == zh and prev[0] and prev[1] and (to_trad is None or prev[0] != prev[1]):
            trad, simp = prev[:2]
        else:
            norm = unicodedata.normalize('NFKC', zh).replace('眞','真')
            if re.fullmatch(r'[\u3400-\u9fff ]+(?:\([^)]*\))?',norm):
                norm = norm.replace(' ','')
            if to_trad is not None:
                # 避免把姓氏「朴、范、余」當一般用字轉換。保留罕用字「鋐」以利手機顯示。
                trad = ''.join(c if c in '朴范余胡涂台征岩彦恒里' else to_trad(c) for c in norm)
                simp = ''.join(c if c=='鋐' else to_simp(c) for c in norm)
            else:
                trad = simp = norm
                unconverted += 1
        if player and player[0] and player[1] == zh and (player[0]!=zh or player[0]==trad or player[4] in ('nihon','kansai')):
            trad = player[0]
        row = [trad, simp, en, ja, ko, zh]
        if not all(valid_name(n) for n in row if n):
            raise ValueError('姓名資料不完整。')
        old[key] = row
    if missing:
        print(f'有 {missing} 位棋手的來源未齊，優先沿用該編號舊譯名，再顯示英文或中文。', file=sys.stderr)
    if unconverted:
        print(f'未安裝 OpenCC，{unconverted} 筆新資料暫用來源中文字形。',file=sys.stderr)
    return old

def block(text, name):
    hits = list(re.finditer(r'<script id="'+name+r'"[^>]*>(.*?)</script>',text,re.DOTALL))
    if len(hits)!=1:
        raise ValueError('找不到唯一的資料區塊 '+name+'，請使用支援五語的原始網頁。')
    return hits[0]

def encoded(data):
    return (json.dumps(data, ensure_ascii=False, separators=(',',':'), sort_keys=True)
            .replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026'))

def refresh(html_text, source_dir=None):
    people = json.loads(block(html_text,'payload')[1])[0]
    m = block(html_text, 'nameIndex')
    old = json.loads(m[1])
    new = build_catalog(people,load_sources(source_dir),old)
    print(f'本期 {len(people)} 人，姓名索引 {len(new)} 人，新增 {len(new.keys()-old.keys())} 人。')
    return html_text[:m.start(1)] + encoded(new) + html_text[m.end(1):]

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('page', type=Path, nargs='?', default=Path('index.html'))
    ap.add_argument('--source-dir', type=Path)
    ap.add_argument('--output', type=Path)
    args = ap.parse_args()
    dest = args.output or args.page.parent/'dist'/'index.html'
    if dest.resolve() == args.page.resolve():
        ap.error('請選擇另一個輸出檔，保留原始頁面。')
    new = refresh(args.page.read_bytes().decode('utf-8'),args.source_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as f:
        tmp = Path(f.name)
        f.write(new.encode('utf-8'))
    try:
        tmp.chmod(0o644)
        os.replace(tmp,dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    print('已產生',dest)

if __name__ == '__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,IndexError,TypeError) as error:
        sys.exit('未發布更新。'+str(error))
