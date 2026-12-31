import unittest
import numpy as np
from bridge import prosody_research as p

class ResearchTest(unittest.TestCase):
    def test_windows(self):
        windows=p.select_windows([dict(start=0,end=5,speaker=1),dict(start=2,end=4,speaker=2)],5)
        self.assertEqual(windows,[(0,2,1),(4,5,1)])
    def test_decode(self):
        scores=np.zeros((1,2,360))
        scores[0,0,180]=.9
        f=p.decode(scores,'rmvpe')
        self.assertAlmostEqual(f[0],10*2**((1997.379408+180*20)/1200))
        self.assertEqual(f[1],0)
    def test_missing_and_agreement(self):
        a=p.agreement(np.array([100.,0.,np.nan]),np.array([101.,100.,100.]))
        self.assertEqual(a['both_voiced'],1)
        self.assertEqual(a['within_50_cents_pct'],100)
        self.assertEqual(a['voicing_agree_pct'],50)
        self.assertEqual(p.analyze(np.zeros(16000),[])['status'],'no_eligible_windows')
    def test_pipeline(self):
        class Fake:
            def __init__(self,root):
                self.sessions={'rmvpe':None,'fcpe':None}
                self.setup=dict.fromkeys(p.MODELS,0)
                self.errors={'praat':'missing'}
            def run(self,name,x):
                return np.full(len(x)//160,100.)
        r=p.analyze(np.zeros(32000),[dict(start=0,end=2,speaker=1)],factory=Fake)
        self.assertEqual(r['status'],'partial')
        self.assertEqual(r['windows'][0]['agreement']['rmvpe/fcpe']['within_50_cents_pct'],100)

    def test_cache(self):
        class Fake:
            def __init__(self, root):
                self.errors={}
                self.setup=dict.fromkeys(p.MODELS,1.)
        cache=p.PitchModelCache(Fake)
        first=cache('a')
        self.assertFalse(first.reused)
        second=cache('a')
        self.assertIs(first,second)
        self.assertTrue(second.reused)
        self.assertEqual(second.setup['rmvpe'],0.)
        second.errors['fcpe']='missing'
        self.assertIsNot(cache('a'),second)

    def test_detail_grid_distinguishes_unvoiced_and_missing(self):
        class Fake:
            def __init__(self,root):
                self.sessions={"rmvpe":None}
                self.setup=dict.fromkeys(p.MODELS,0)
                self.errors={}
            def run(self,name,x):
                return np.array([100.,0.,np.nan])
        r=p.analyze(np.zeros(32000),[dict(start=0,end=2,speaker=1)],factory=Fake,include_tracks=True)
        m=r["windows"][0]["models"]["rmvpe"]
        self.assertEqual(m["f0_grid_s"], .01)
        self.assertEqual(m["f0_hz"], [100.,0.,None])
