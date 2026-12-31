import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import test_lab


class TestLabTest(unittest.TestCase):
    def test_receive_and_limit(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'media'
            self.assertEqual(test_lab.receive(io.BytesIO(b'a'),p),1)
            self.assertEqual(p.read_bytes(),b'a')
            with patch.object(test_lab,'MAX_BYTES',2):
                with self.assertRaises(ValueError):
                    test_lab.receive(io.BytesIO(b'abc'),Path(d)/'large')

    def test_modalities_and_failure(self):
        with patch.object(test_lab,'audio_analysis',side_effect=ValueError('bad')) as audio, patch.object(test_lab,'visual_analysis',return_value={'status':'ok','frames':[]}) as image:
            data=test_lab.run(Path('media'),'video','a'*32,None)
            self.assertEqual(data['audio']['status'],'unavailable')
            self.assertEqual(data['visual']['status'],'ok')
            test_lab.run(Path('media'),'image','b'*32,None)
            self.assertEqual(audio.call_count,1)
            self.assertEqual(image.call_count,2)

    def test_never_infer_unavailable_expression(self):
        rows=test_lab.describe({'visual':{'frames':[{'at_s':0,'faces':2},{'at_s':1,'faces':1,'ferplus':{'dominant':'arg','confidence':.3}}]}})
        self.assertIn('otillräckligt underlag',rows[0])
        self.assertNotIn('arg', '\n'.join(rows))
