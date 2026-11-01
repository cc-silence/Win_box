import json
from pathlib import Path
import tempfile
import unittest
from scripts.local_build_storage import finalize_local_publication

class LocalBuildStorageTests(unittest.TestCase):
    def make_job(self, root):
        folder = root/'build/app-update-publish/2.1.5_alpha_abcdef123456'
        (folder/'blobs').mkdir(parents=True)
        (folder/'blobs/a.z').write_bytes(b'abc')
        job = folder/'publish-job.json'
        job.write_text('{}',encoding='utf-8')
        return job

    def test_success_removes_payload_keeps_audit_and_failed_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);job=self.make_job(root)
            for name,status in [('done','cleaned'),('failed','failed')]:
                session=root/'build/app-update-cleanup'/name
                (session/'files').mkdir(parents=True)
                (session/'files/a.zip').write_bytes(b'payload')
                (session/'cleanup.json').write_text(json.dumps({'status':status}),encoding='utf-8')
            self.assertEqual(finalize_local_publication(root,job),10)
            self.assertTrue(job.exists())
            self.assertFalse((job.parent/'blobs').exists())
            self.assertTrue((root/'build/app-update-cleanup/done/cleanup.json').exists())
            self.assertTrue((root/'build/app-update-cleanup/failed/files/a.zip').exists())
            self.assertEqual(finalize_local_publication(root,job),0)

    def test_unknown_folder_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);job=self.make_job(root)
            with self.assertRaises(ValueError):
                finalize_local_publication(root,root/'build/reference/publish-job.json')
            self.assertTrue((job.parent/'blobs/a.z').exists())

    def test_resource_batch_uses_the_same_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);job=self.make_job(root)
            folder=job.parent.with_name('resources_2.1.5_alpha_3')
            job.parent.rename(folder)
            self.assertEqual(finalize_local_publication(root,folder/'publish-job.json'),3)
            self.assertFalse((folder/'blobs').exists())

if __name__=='__main__':
    unittest.main()
