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
        self.assertEqual(starts(date(2029,12,23)),(ANCHOR,date(2026,12,24)))
        self.assertEqual(starts(date(2029,12,24)),(date(2019,12,25),date(2026,12,25)))
        self.assertEqual(starts(date(2032,2,29)),(date(2022,3,1),date(2029,3,1)))
        self.assertEqual(starts(date(2030,12,31)),(date(2021,1,1),date(2028,1,1)))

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
        stats=audit(self.people,self.games,[date.fromisoformat(s[k]) for k in ('begin','end','recent')],self.games)
        self.assertGreater(stats[0],10000)
        self.assertGreaterEqual(stats[1],50)
        self.assertEqual(self.store['origin']['info']['end'],'2026-12-23')
        with self.assertRaises(ValueError):
            audit(self.people,[],[date.fromisoformat(s[k]) for k in ('begin','end','recent')],self.games)

if __name__=='__main__': unittest.main()
