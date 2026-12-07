import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from scripts import compare_index_ablation as runner


class AblationGuardTest(TestCase):
    def run_fixture(self,report):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        directory=Path(temp.name);(directory/'report.json').write_text(json.dumps(report))
        return directory

    def test_terminal_failed_and_completed_slots_are_never_regenerated(self):
        directory=self.run_fixture({'cases':[{'id':'case','order':['legacy','compact'],
            'legacy':{'status':'failed'},'compact':{'status':'completed'}}]})
        with patch.object(runner,'EXPERIMENT',directory),patch.object(runner,'prepare',return_value={}),patch.object(runner,'verify'),patch.object(runner,'CompactHarness') as model:
            runner.run()
        model.assert_not_called()
        self.assertEqual(json.loads((directory/'report.json').read_text())['cases'][0]['legacy']['status'],'failed')

    def test_interrupted_slot_requires_accounting_instead_of_paid_resume(self):
        directory=self.run_fixture({'cases':[{'id':'case','order':['legacy','compact'],
            'legacy':{'status':'running'},'compact':None}]})
        with patch.object(runner,'EXPERIMENT',directory),patch.object(runner,'prepare',return_value={}),patch.object(runner,'verify'),patch.object(runner,'CompactHarness') as model:
            with self.assertRaisesRegex(RuntimeError,'Interrupted slot'):runner.run()
        model.assert_not_called()

    def test_changed_frozen_code_aborts_before_model_call(self):
        with patch.object(runner,'code_hashes',return_value={'changed':'hash'}):
            with self.assertRaisesRegex(RuntimeError,'code changed'):runner.verify({'code_sha256':{'original':'hash'}})
