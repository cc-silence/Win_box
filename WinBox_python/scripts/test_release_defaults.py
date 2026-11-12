"""Fixed release defaults and runtime-configuration isolation."""
from pathlib import Path
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from scripts import build_release as build, release_pipeline as pipeline
from scripts.release_config import CONFIG_FILES, OFFICIAL_CONFIG_FILES, release_config_datas, validate_defaults, verify_release_config

class ReleaseDefaultsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        shutil.copytree(build.ROOT_DIR/"release_defaults",self.root/"release_defaults")
        (self.root/"config").mkdir()
        for name in OFFICIAL_CONFIG_FILES:
            shutil.copy2(self.root/"release_defaults/config"/name,self.root/"config"/name)
        (self.root/"config/settings.ini").write_text("[ui]\ntheme=private\n",encoding="utf-8")
        (self.root/"config/private.bak").write_text("must never ship",encoding="utf-8")

    def test_resources_never_collect_runtime_config_or_backup(self):
        entries=release_config_datas(self.root)
        self.assertEqual(len(entries),len(CONFIG_FILES))
        for source,_ in entries:
            self.assertEqual("release_defaults" not in source, Path(source).name in OFFICIAL_CONFIG_FILES)
        self.assertFalse(any("private.bak" in source for source,_ in entries))
        before=entries
        (self.root/"config/settings.ini").write_text("[ui]\ntheme=changed\n",encoding="utf-8")
        self.assertEqual(before,release_config_datas(self.root))

    def test_missing_defaults_fail_without_runtime_fallback(self):
        (self.root/"release_defaults/config/settings.ini").unlink()
        with self.assertRaisesRegex(ValueError,"inventory"):release_config_datas(self.root)

    def test_unknown_backup_metadata_and_credentials_rejected(self):
        config=self.root/"release_defaults/config"
        (config/"private.bak").touch()
        with self.assertRaisesRegex(ValueError,"inventory"):validate_defaults(self.root)
        (config/"private.bak").unlink()
        path=config/"proxy_config.json";original=path.read_bytes()
        for payload in ({"secret":"private"},{"_winbox":{"last_write_ms":123}}):
            path.write_text(json.dumps(payload),encoding="utf-8")
            with self.assertRaises(ValueError):validate_defaults(self.root)
        path.write_bytes(original)

    def test_snapshot_excludes_live_configuration_but_includes_defaults(self):
        with patch.object(build,"ROOT_DIR",self.root):
            before=pipeline.source_inventory(build)
            (self.root/"config/settings.ini").write_text("[ui]\ntheme=other\n",encoding="utf-8")
            self.assertEqual(before,pipeline.source_inventory(build))
            self.assertTrue(any(name.startswith("release_defaults/") for name in before))
            self.assertTrue(all("config/"+name in before for name in OFFICIAL_CONFIG_FILES))
            path=self.root/"release_defaults/config/settings.ini"
            path.write_text(path.read_text(encoding="utf-8")+"\n",encoding="utf-8")
            self.assertNotEqual(before,pipeline.source_inventory(build))

    def test_release_directory_and_zip_must_match_fixed_defaults(self):
        config=self.root/"package/config";shutil.copytree(self.root/"release_defaults/config",config)
        verify_release_config(config,self.root)
        archive=self.root/"package.zip"
        with zipfile.ZipFile(archive,"w") as handle:
            for p in config.rglob("*"):
                if p.is_file():handle.write(p,"config/"+p.relative_to(config).as_posix())
        with zipfile.ZipFile(archive) as handle:verify_release_config(zipfile.Path(handle,"config/"),self.root)
        (config/"settings.ini").write_text("[ui]\ntheme=private\n",encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"differs"):verify_release_config(config,self.root)

if __name__=="__main__":unittest.main()
