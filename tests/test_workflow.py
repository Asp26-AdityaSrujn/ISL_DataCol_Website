import os,sys,tempfile,json, time, unittest
from pathlib import Path
from fastapi.testclient import TestClient
TMP=tempfile.TemporaryDirectory(); os.environ['ISL_DATA']=TMP.name; os.environ['ISL_TOKEN']='test-token'
sys.path.insert(0,str(Path(__file__).resolve().parents[1])); import server
class Workflow(unittest.TestCase):
 def test_workflow(self):
  with TestClient(server.APP) as c:
   h={'x-token':'test-token'}
   self.assertEqual(c.get('/api/state').status_code,401)
   base={'participant':'P001','gloss':'G001','repetition':1,'roles':['left'],'consent':True,'placement':True,'condition':'low_light'}
   self.assertEqual(c.post('/api/start',json=base,headers=h).status_code,409)
   self.assertEqual(c.post('/api/phone/left/heartbeat',json={'client':'test','ready':True},headers=h).status_code,200)
   self.assertEqual(c.post('/api/phone/left/heartbeat',json={'client':'duplicate','ready':True},headers=h).status_code,409)
   a=c.post('/api/start',json=base,headers=h); self.assertEqual(a.status_code,200,a.text); t=a.json()['id']
   self.assertEqual(c.post('/api/start',json=base,headers=h).status_code,409)
   self.assertEqual(c.post('/api/stop',headers=h).status_code,200)
   p=f'/api/upload/{t}/left'; self.assertEqual(c.put(p+'/video.webm',content=b'test-only bytes',headers=h).status_code,200)
   self.assertEqual(c.put(p+'/video.webm',content=b'different',headers=h).status_code,409)
   self.assertEqual(c.put(p+'/timing.json',content=b'{}',headers=h).status_code,200)
   self.assertTrue(c.post(p+'/finish',json={'ok':True},headers=h).json()['ok'])
   self.assertEqual(c.get(f'/api/takes/{t}',headers=h).json()['status'],'review')
   self.assertEqual(c.post(f'/api/takes/{t}/review',json={'decision':'approved_pilot'},headers=h).status_code,200)
   self.assertEqual(c.patch(f'/api/takes/{t}',json={'notes':'updated'},headers=h).status_code,200)
   a=c.post('/api/start',json=base,headers=h); self.assertEqual(a.status_code,200,a.text); t2=a.json()['id']; self.assertNotEqual(t,t2)
   c.post('/api/stop',headers=h); c.post(f'/api/upload/{t2}/left/finish',json={'ok':False},headers=h)
   self.assertEqual(c.get(f'/api/takes/{t2}',headers=h).json()['status'],'incomplete')
   self.assertEqual(c.post(f'/api/takes/{t2}/review',json={'decision':'approved_pilot'},headers=h).status_code,409)
   self.assertEqual(c.post(f'/api/takes/{t2}/review',json={'decision':'retake'},headers=h).status_code,200)
if __name__=='__main__':unittest.main()
