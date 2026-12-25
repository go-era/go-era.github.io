"""Run python -m unittest test_update in the project root. No network is used."""
from update import *
import unittest, copy

class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page=(HERE/'public/index.html').read_text(encoding='utf8')
        cls.store=getblock(cls.page,'eraLibrary')
        cls.people,cls.games=getblock(cls.page,'payload')
        cls.names=getblock(cls.page,'nameIndex')

    def test_calendar(self):
        self.assertEqual(starts(date(2026,12,23)),(ANCHOR,date(2023,12,24)))
        self.assertEqual(starts(date(2029,8,26)),(date(2019,8,27),date(2026,8,27)))
        self.assertEqual(starts(date(2029,8,27)),(date(2019,8,28),date(2026,8,28)))
        self.assertEqual(starts(date(2029,12,23)),(date(2019,12,24),date(2026,12,24)))
        self.assertEqual(starts(date(2029,12,24)),(date(2019,12,25),date(2026,12,25)))
        self.assertEqual(starts(date(2032,2,29)),(date(2022,3,1),date(2029,3,1)))
        self.assertEqual(starts(date(2030,12,31)),(date(2021,1,1),date(2028,1,1)))

    def test_launch_edition(self):
        frame=self.store['origin']
        info=frame['info']
        self.assertEqual((info['begin'],info['end'],info['recent']),
                         ('2019-08-27','2026-12-23','2023-12-24'))
        people,duels,names=json.loads(gzip.decompress(base64.b64decode(frame['data'])))
        self.assertEqual({p[2] for p in people},set(names))
        dates=[d for _,_,gs in duels for d,_ in gs]
        self.assertEqual(min(dates),190827)
        self.assertEqual(sum(d<191224 for d in dates),807)
        self.assertEqual(len(dates),17963)
        pairs=[(i,j) for i,j,_ in duels]
        self.assertEqual(len(pairs),len(set(pairs)))
        bounds=[date.fromisoformat(info[k]) for k in ('begin','end','recent')]
        self.assertEqual(audit(people,duels,bounds,duels),(17963,89,4278))

    def test_first_of_month(self):
        a=copy.deepcopy(self.store)
        a['months']={}
        def go(timestamp):
            return seal_month(a,datetime.fromisoformat(timestamp),self.people,self.games,self.names)
        self.assertFalse(go('2026-12-31T15:59:00+00:00'))
        self.assertTrue(go('2027-01-01T00:00:00+00:00'))
        saved=copy.deepcopy(a['months']['2027-01'])
        a['latest']['end']='2027-01-01'
        self.assertFalse(go('2027-01-01T16:00:00+08:00'))
        self.assertEqual(saved,a['months']['2027-01'])
        self.assertFalse(go('2027-01-02T08:00:00+08:00'))
        self.assertTrue(go('2027-02-01T08:00:00+08:00'))
        self.assertEqual(sorted(a['months']),['2027-01','2027-02'])
        self.assertEqual(a['origin'],self.store['origin'])
        self.assertEqual(json.loads(gzip.decompress(base64.b64decode(saved['data'])))[:2],[self.people,self.games])

    def test_affiliations(self):
        ranks=[('ID_new','新名字',3600,'jp'),('1313','申眞諝',3500,'cn')]
        registry={'1313':['kr','kr']}
        flags,alerts,entrants=choose_clubs(ranks,registry,{},self.people)
        self.assertEqual(flags,['pending','pending'])
        self.assertEqual(len(alerts),2)
        self.assertEqual(entrants,[[1,'ID_new']])
        flags,alerts,_=choose_clubs(ranks,registry,{'ID_new':{'club':'kansai','region':'jp'}},self.people)
        self.assertEqual(flags[0],'kansai')
        self.assertEqual(len(alerts),1)

    def test_data(self):
        s=self.store['latest']
        self.assertEqual(starts(date.fromisoformat(s['end'])),
                         (date.fromisoformat(s['begin']),date.fromisoformat(s['recent'])))
        stats=audit(self.people,self.games,[date.fromisoformat(s[k]) for k in ('begin','end','recent')],self.games)
        self.assertGreater(stats[0],10000)
        self.assertGreaterEqual(stats[1],50)
        self.assertEqual(self.store['origin']['info']['end'],'2026-12-23')
        with self.assertRaises(ValueError):
            audit(self.people,[],[date.fromisoformat(s[k]) for k in ('begin','end','recent')],self.games)

    def test_top_three_follow_players_by_id(self):
        past={date(1999,1,1):['retired','current','outside']}
        seen={}
        one=[('future',),('current',),('third',)]+[(str(i),) for i in range(97)]
        remember_top3(seen,date(2027,4,5),one)
        db=seen['observedTop3']
        self.assertEqual(set(eligible_legends(past,db,one,date(2027,4,5))),{'retired','outside'})
        two=one[1:]+[('new',),('future',)]
        self.assertEqual(eligible_legends(past,db,two,date(2027,4,6))['future'],[1,'2027-04-05',False])
        self.assertNotIn('future',eligible_legends(past,db,two,date(2027,4,4)))
        self.assertIn('future',eligible_legends(past,db,two[:100],date(2027,4,7)))
        self.assertNotIn('future',eligible_legends(past,db,one,date(2027,4,8)))

    def test_legends_and_archives(self):
        live=self.store['latest']
        people=self.people
        today={p[2] for p in people[:100]}
        keys={row['id'] for row in live['legends']}
        self.assertFalse(keys & today)
        self.assertEqual(len(keys),len(live['legends']))
        self.assertTrue({p[2] for p in people[:3]} <= self.store['observedTop3'].keys())
        self.assertTrue(self.store['observedTop3'].keys()-today <= keys)
        for row in live['legends']:
            pos=row['world']
            self.assertTrue(pos is None or pos>100)
            self.assertEqual(pos is None,row['elo'] is None)
            if pos and pos<=300:
                self.assertEqual(people[pos-1][2],row['id'])
            peak,when,_=row['evidence']
            self.assertIn(peak,[1,2,3])
            self.assertLessEqual(when,live['end'])
            self.assertEqual(len(row['names']),6)
            self.assertLessEqual(sum(len(g) for j,g in row['pairs']),row['total'])
            self.assertEqual(len(row['pairs']),len(set(j for j,g in row['pairs'])))
            lo,hi=[int(live[k][2:].replace('-','')) for k in ['begin','end']]
            for j,g in row['pairs']:
                self.assertTrue(1<=j<=300 and people[j-1][2]!=row['id'])
                self.assertTrue(g and all(lo<=d<=hi and v in range(4) for d,v in g))
        start={p['id']:p for p in self.store['origin']['info']['legends']}
        self.assertEqual(len(start),13)
        for k in ('5','193'):
            self.assertEqual(start[k]['total'],0)
            self.assertIsNone(start[k]['world'])
            self.assertEqual(start[k]['pairs'],[])
        self.assertGreater(start['98']['world'],300)
        self.assertTrue(start['98']['pairs'])

if __name__=='__main__': unittest.main()
