"""Offline release history, per-file updates and persistent rollback regressions."""
import base64
import hashlib
import json
import os
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace
from modules.app_update_services.catalog import parse_catalog,managed_path,history_text,BASELINE
from modules.app_update_services.manifest import Release,canonical
from modules.app_update_services.planner import make_plan
from modules.app_update_services.transfer import unpack_blob
from modules.app_update_services.transaction import apply,rollback,atomic_json
from scripts.app_update_catalog import artifacts


def entry(path,body):
    zipped=zlib.compress(body,6)
    return dict(path=path,sha256=hashlib.sha256(body).hexdigest(),size=len(body),
                blob_sha256=hashlib.sha256(zipped).hexdigest(),blob_size=len(zipped))


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"installed";self.root.mkdir()
        self.stage=self.root/".winbox-update"/("a"*64);self.stage.mkdir(parents=True)
        self.addCleanup(patch.stopall)
        patch.dict(os.environ,{"WINBOX_USER_CONFIG_DIR":str(Path(self.temp.name)/"user")}).start()
        self.old=b"old program";self.new=b"new program";self.script=b"print('new script')\n"
        (self.root/"WinBox.exe").write_bytes(self.old)
        self.entries=[entry("WinBox.exe",self.new),entry("user_scripts/download_link/provider.py",self.script)]
        self.catalog={"schema":1,"version":"2.0.12_alpha","files":self.entries,"retired":[],
                      "history":[{"version":f"2.0.{n}_alpha","notes":f"Changes {n}","published_at":"2026-10-19T12:00:00+08:00"} for n in range(8,13)],
                      "migrations":[{"version":f"2.0.{n}_alpha","file":"settings.ini","defaults":{"ui":{f"new_{n}":str(n),"theme":"default"}}} for n in range(9,13)]}
        for item,body in zip(self.entries,[self.new,self.script]):(self.stage/(item["sha256"]+".file")).write_bytes(body)
        atomic_json(self.root/BASELINE,{"version":"2.0.8_alpha","files":[{"path":"WinBox.exe","sha256":hashlib.sha256(self.old).hexdigest(),"size":len(self.old)}]})

    def release(self,data):
        return Release(self.catalog["version"],"notes","https://example.com/full.zip","b"*64,100,"2026-10-19T12:00:00+08:00",
                       "https://example.com/catalog/a.json",hashlib.sha256(data).hexdigest(),len(data))

    def test_signed_catalog_history_across_four_versions(self):
        data=canonical(self.catalog);parsed=parse_catalog(data,self.release(data))
        text=history_text(parsed,"2.0.8_alpha")
        for n in range(9,13):self.assertIn(f"Changes {n}",text)
        self.assertNotIn("Changes 8",text)
        self.assertIn("Changes 8",history_text(parsed,"2.0.12_alpha",True))
        with self.assertRaises(ValueError):parse_catalog(data+b" ",self.release(data))

    def test_protected_paths_and_windows_aliases(self):
        for path in ("config/settings.ini","../WinBox.exe","resources/../config/x","resources/NUL.txt",
                     "resources/file.","resources/file:stream","resources\\a",BASELINE,"images//x"):
            with self.subTest(path=path),self.assertRaises(ValueError):managed_path(path)
        changed=dict(self.catalog,files=self.entries+[dict(self.entries[0],path="winbox.exe")])
        data=canonical(changed)
        with self.assertRaises(ValueError):parse_catalog(data,self.release(data))

    def test_only_missing_or_changed_files_download(self):
        plan=make_plan(self.root,self.catalog)
        self.assertEqual(len(plan["files"]),2)
        (self.root/"WinBox.exe").write_bytes(self.new)
        plan=make_plan(self.root,self.catalog)
        self.assertEqual([item["path"] for item in plan["files"]],[self.entries[1]["path"]])
        self.assertEqual(plan["download_bytes"],self.entries[1]["blob_size"])

    def test_user_script_conflict_and_extra_file_preserved(self):
        path=self.root/self.entries[1]["path"];path.parent.mkdir(parents=True);path.write_bytes(b"my edits")
        extra=path.with_name("custom.py");extra.write_bytes(b"my own file")
        plan=make_plan(self.root,self.catalog)
        self.assertIn(self.entries[1]["path"],plan["conflicts"])
        with self.assertRaises(ValueError):apply(self.root,self.stage,self.catalog)
        self.assertEqual((self.root/"WinBox.exe").read_bytes(),self.old)
        self.assertEqual(extra.read_bytes(),b"my own file")

    def test_cross_version_install_and_missing_defaults_preserve_user_values(self):
        config=self.root/"config/settings.ini";config.parent.mkdir();config.write_text("[ui]\ntheme = my-theme\ncustom = keep\n",encoding="utf-8")
        original_json=self.root/"config/software_items.json";original_json.write_bytes(b'{"my":"data"}')
        stages=[]
        apply(self.root,self.stage,self.catalog,stage_progress=lambda phase,done=0,total=0:stages.append((phase,done,total)))
        phases=[item[0] for item in stages]
        self.assertLess(phases.index("backup"),phases.index("installing"))
        self.assertLess(phases.index("installing"),phases.index("migrating"))
        self.assertTrue(any(phase=="installing" and done==total and total>0 for phase,done,total in stages))
        self.assertEqual((self.root/"WinBox.exe").read_bytes(),self.new)
        self.assertEqual(original_json.read_bytes(),b'{"my":"data"}')
        from configparser import ConfigParser
        saved=ConfigParser();saved.read(config,encoding="utf-8")
        self.assertEqual(saved.get("ui","theme"),"my-theme")
        self.assertEqual(saved.get("ui","custom"),"keep")
        for n in range(9,13):self.assertEqual(saved.get("ui",f"new_{n}"),str(n))
        self.assertEqual(json.loads((self.stage/"journal.json").read_text())["state"],"complete")
        self.assertFalse((self.root/".winbox-update/active.json").exists())

    def test_failed_new_start_restores_program_and_exact_config_bytes(self):
        config=self.root/"config/settings.ini";config.parent.mkdir();before=b"[ui]\r\ntheme=my-theme\r\n";config.write_bytes(before)
        def fail():raise RuntimeError("new startup failed")
        with self.assertRaises(RuntimeError):apply(self.root,self.stage,self.catalog,fail)
        self.assertEqual((self.root/"WinBox.exe").read_bytes(),self.old)
        self.assertEqual(config.read_bytes(),before)
        self.assertFalse((self.root/self.entries[1]["path"]).exists())
        self.assertEqual(json.loads((self.stage/"journal.json").read_text())["state"],"rolled_back")

    def test_interrupted_transaction_is_recovered_from_journal(self):
        backup=self.stage/"backup";backup.mkdir();(backup/"0").write_bytes(self.old)
        atomic_json(self.stage/"journal.json",{"state":"applying","entries":[{"path":"WinBox.exe","before":hashlib.sha256(self.old).hexdigest()}]})
        (self.root/"WinBox.exe").write_bytes(self.new)
        rollback(self.root,self.stage)
        self.assertEqual((self.root/"WinBox.exe").read_bytes(),self.old)

    def test_retired_files_delete_only_when_unmodified_and_rollback_restores(self):
        old=self.root/"resources/retired.dll";old.parent.mkdir(exist_ok=True);old.write_bytes(b"old library")
        baseline=json.loads((self.root/BASELINE).read_text());baseline["files"].append(entry("resources/retired.dll",b"old library"));atomic_json(self.root/BASELINE,baseline)
        self.catalog["retired"]=["resources/retired.dll"]
        self.assertEqual(len(make_plan(self.root,self.catalog)["removed"]),1)
        with self.assertRaises(RuntimeError):apply(self.root,self.stage,self.catalog,lambda:(_ for _ in ()).throw(RuntimeError()))
        self.assertEqual(old.read_bytes(),b"old library")
        old.write_bytes(b"local edits")
        self.assertIn("resources/retired.dll",make_plan(self.root,self.catalog)["conflicts"])

    def test_unknown_retired_files_are_preserved_without_blocking_update(self):
        path=self.root/'resources/legacy.dll';path.parent.mkdir(exist_ok=True);path.write_bytes(b'unknown legacy file')
        for field in ('retired','retired_candidates'):
            with self.subTest(field=field):
                catalog=dict(self.catalog,retired=[],retired_candidates=[])
                catalog[field]=['resources/legacy.dll']
                plan=make_plan(self.root,catalog)
                self.assertEqual(plan['conflicts'],[])
                self.assertEqual(plan['removed'],[])
                self.assertEqual(path.read_bytes(),b'unknown legacy file')

    def test_signed_retired_fingerprint_requires_exact_match_and_rolls_back(self):
        path=self.root/'resources/legacy.dll';path.parent.mkdir(exist_ok=True);path.write_bytes(b'official legacy file')
        self.catalog.update(retired_candidates=['resources/legacy.dll'],
            retired_hashes={'resources/legacy.dll':hashlib.sha256(b'official legacy file').hexdigest()})
        data=canonical(self.catalog);parse_catalog(data,self.release(data))
        self.assertEqual(len(make_plan(self.root,self.catalog)['removed']),1)
        with self.assertRaises(RuntimeError):
            apply(self.root,self.stage,self.catalog,lambda:(_ for _ in ()).throw(RuntimeError()))
        self.assertEqual(path.read_bytes(),b'official legacy file')
        path.write_bytes(b'user changes')
        self.assertIn('resources/legacy.dll',make_plan(self.root,self.catalog)['conflicts'])

    def test_retired_candidates_and_fingerprints_reject_unsafe_metadata(self):
        for values in ({'retired_candidates':['../outside']},
                       {'retired_candidates':['WinBox.exe']},
                       {'retired_hashes':{'resources/unknown.dll':'a'*64}},
                       {'retired_candidates':['resources/legacy.dll'],'retired_hashes':{'resources/legacy.dll':'bad'}}):
            with self.subTest(values=values):
                data=canonical(dict(self.catalog,**values))
                with self.assertRaises(ValueError):parse_catalog(data,self.release(data))

    def test_new_startup_cleans_verified_residue_after_legacy_upgrade(self):
        from modules.app_update_services.retirement import cleanup_retired
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        old=self.root/'resources/legacy.dll';old.parent.mkdir(exist_ok=True);old.write_bytes(b'official retired')
        self.catalog.update(retired_candidates=['resources/legacy.dll'],
            retired_hashes={'resources/legacy.dll':hashlib.sha256(b'official retired').hexdigest()})
        for item,body in zip(self.entries,[self.new,self.script]):
            path=self.root/item['path'];path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(body)
        atomic_json(self.root/BASELINE,{'version':self.catalog['version'],'files':self.entries})
        data=canonical(self.catalog);release=self.release(data)
        stage=self.root/'.winbox-update'/release.catalog_sha256;stage.mkdir()
        private=Ed25519PrivateKey.generate()
        public=base64.b64encode(private.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)).decode()
        payload=dict(schema=1,product='WinBox',platform='win-x64',version=release.version,notes='',url=release.url,
            sha256=release.sha256,size=release.size,published_at=release.published_at,
            catalog_url=release.catalog_url,catalog_sha256=release.catalog_sha256,catalog_size=release.catalog_size)
        (stage/'catalog.json').write_bytes(data)
        (stage/'manifest.json').write_bytes(canonical({'payload':payload,'signature':base64.b64encode(private.sign(canonical(payload))).decode()}))
        atomic_json(stage/'journal.json',{'state':'complete','entries':[]})
        with patch('modules.app_update_services.retirement.PUBLIC_KEY',public):
            cleanup_retired(self.root)
            self.assertFalse(old.exists())
            self.assertEqual((self.root/'WinBox.exe').read_bytes(),self.new)
            self.assertEqual(json.loads((stage/'journal.json').read_text())['state'],'complete')
            self.assertTrue((stage/'backup').is_dir())
            with patch('modules.app_update_services.retirement.make_plan') as planned:
                cleanup_retired(self.root);planned.assert_not_called()

    def test_compression_bounds_and_dual_fingerprints(self):
        data=b"a"*1000000;item=entry("resources/test",data);compressed=self.stage/"blob";compressed.write_bytes(zlib.compress(data,6));target=self.stage/"file"
        unpack_blob(compressed,target,item);self.assertEqual(target.read_bytes(),data)
        with self.assertRaises(ValueError):unpack_blob(compressed,target,dict(item,size=10))
        compressed.write_bytes(b"tampered")
        with self.assertRaises(ValueError):unpack_blob(compressed,target,item)

    def test_publish_reuses_unchanged_blob_and_accumulates_history(self):
        archive=Path(self.temp.name)/"release.zip"
        with zipfile.ZipFile(archive,"w") as zipped:
            zipped.writestr("WinBox/WinBox.exe",self.new)
            zipped.writestr("WinBox/config/settings.ini",b"never update user config")
        payload={"version":"2.0.12_alpha","notes":"latest","published_at":"2026-10-19T12:00:00+08:00","url":"https://example.com/files/a/full.zip"}
        previous={"files":[entry("resources/retired.dll",b"old")],"history":self.catalog["history"][:-1]}
        catalog,objects,reference=artifacts(archive,Path(self.temp.name)/"out",payload,previous)
        self.assertEqual(len(catalog["history"]),5)
        self.assertEqual(catalog['retired'],[])
        self.assertEqual(catalog['retired_candidates'],['resources/retired.dll'])
        self.assertEqual(catalog['retired_hashes']['resources/retired.dll'],hashlib.sha256(b'old').hexdigest())
        self.assertEqual(len(catalog["files"]),1)
        self.assertTrue(reference["catalog_sha256"])
        self.assertEqual(len(objects),2)

    def test_publish_accumulates_official_item_history(self):
        archive=Path(self.temp.name)/"history.zip"
        snapshots={name:{'items':[{'id':'new'}]} for name in ('software_items.json','quick_settings.json','command_items.json')}
        snapshots['update_settings.json']={'display_positions':{'items':[{'id':'new'}]}}
        with zipfile.ZipFile(archive,'w') as zipped:
            zipped.writestr('WinBox/WinBox.exe', self.new)
            for name,value in snapshots.items(): zipped.writestr('WinBox/config/'+name,json.dumps(value))
        payload={'version':'2.0.12_alpha','notes':'latest','published_at':'2026-10-19T12:00:00+08:00','url':'https://example.com/files/a/full.zip'}
        previous={'files':[],'history':self.catalog['history'][:-1],
                  'official_config_ids':{'quick_settings.json':['retired-earlier']},
                  'official_configs':{'quick_settings.json':{'items':[{'id':'retired-previous'}]}}}
        catalog,_,_=artifacts(archive,Path(self.temp.name)/'history-out',payload,previous)
        ids=catalog['official_config_ids']['quick_settings.json']
        self.assertTrue({'new','retired-earlier','retired-previous'}.issubset(set(ids)))
        self.assertEqual(catalog['official_configs'],snapshots)

    def test_script_only_publication_changes_no_program_binary(self):
        from scripts.publish_resource_update import prepare
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        from modules.app_update_services.manifest import verify_manifest
        key=Ed25519PrivateKey.generate()
        public=base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)).decode()
        relative=self.entries[1]["path"]
        path=self.root/relative;path.parent.mkdir(parents=True);path.write_bytes(self.script)
        previous=dict(self.catalog,files=[self.entries[0],entry(relative,b"old provider")])
        payload=dict(schema=1,product="WinBox",platform="win-x64",version="2.0.12_alpha",notes="program",
                     url="https://example.com/files/"+"b"*64+"/WinBox_v2.0.12_alpha_20261019_1200.zip",sha256="b"*64,size=100000000,
                     published_at="2026-10-19T12:00:00+08:00",catalog_url="https://example.com/catalog/"+"c"*64+".json")
        job_path=prepare(self.root,payload,previous,"d"*64,[relative],"fixed provider only",key,public)
        job=json.loads(job_path.read_text());release=verify_manifest(Path(job["manifest"]).read_bytes(),public)
        self.assertIsNone(job["archive"]);self.assertEqual(release.version,payload["version"])
        self.assertEqual(release.resource_revision,1);self.assertEqual(len(job["objects"]),2)
        catalog_object=next(item for item in job["objects"] if item["key"].startswith("catalog/"))
        catalog=parse_catalog(Path(catalog_object["path"]).read_bytes(),release)
        self.assertEqual(catalog["files"][0]["sha256"],self.entries[0]["sha256"])
        self.assertEqual(release.notes, "")
        self.assertTrue(all(item["notes"] == "" for item in catalog["history"]))
        self.assertNotIn("fixed provider only",history_text(catalog,payload["version"],current_revision=0))
        self.assertEqual(history_text(catalog,payload["version"],current_revision=1),"")
        self.assertIsNone(prepare(self.root,payload,catalog,"d"*64,[relative],"same bytes",key,public))
        with self.assertRaises(ValueError):prepare(self.root,payload,previous,"d"*64,["WinBox.exe"],"bad",key,public)


if __name__=="__main__":unittest.main()
