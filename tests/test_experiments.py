import importlib.util
import json
import pathlib
import sys
import tempfile
import types
import unittest
import test_pa

ROOT = pathlib.Path(__file__).resolve().parents[1]
pkg = types.ModuleType('exp_test'); pkg.__path__ = []
sys.modules['exp_test'] = pkg

def load(name,file):
    spec = importlib.util.spec_from_file_location(name,ROOT/'klipper'/file)
    obj = importlib.util.module_from_spec(spec); sys.modules[name] = obj; spec.loader.exec_module(obj); return obj

sys.modules['exp_test.bdpressure_pa_math'] = test_pa.maths
maths = load('exp_test.bdpressure_experiment_math','bdpressure_experiment_math.py')
experiments = load('exp_test.bdpressure_experiments','bdpressure_experiments.py')

class MathTests(unittest.TestCase):
    def test_orca_rows(self):
        rows = [dict(accepted=True,advance=.04,flow=q,acceleration=a) for q,a in maths.cells('4,8','1000,2000')]
        output = maths.orca_csv(rows)
        self.assertEqual(len(output.splitlines()),4)
        self.assertEqual(output.splitlines()[0],'0.040000, 4.000000, 1000.000000')
        for bad in (rows[:1],rows+[rows[0]], [dict(r,accepted=False) for r in rows]):
            with self.assertRaises(ValueError): maths.orca_csv(bad)
    def test_invalid_grid(self):
        for q,a in [('4,4','1000,2000'),('4,nan','1000,2000'),('4','1000,2000')]:
            with self.assertRaises(ValueError): maths.cells(q,a)
    def test_irregular_grid(self):
        self.assertEqual(maths.irregular_cells('500:4,8|2000:4,8,12'),[(4,500),(8,500),(4,2000),(8,2000),(12,2000)])
        with self.assertRaises(ValueError): maths.irregular_cells('500:4|2000:4,8')
        with self.assertRaises(ValueError): maths.irregular_cells('500:4,8|500:8,12')
    def test_signed_force_fit(self):
        for slope in (-100,100):
            points = [dict(force=f,raw=6000+slope*f,temperature=210) for f in (0,.5,1)]
            fit = maths.force_fit(points)
            self.assertEqual(fit['r2'],1)
            self.assertAlmostEqual(maths.force_newtons(6000+slope*.7,fit),.7)
        with self.assertRaises(ValueError): maths.force_fit(points[:2])
        with self.assertRaises(ValueError): maths.force_fit([dict(p,raw=0) for p in points])
    def test_probe_outlier_rejection(self):
        result = maths.probe_quality([.001,.002,0,.001,.1])
        self.assertEqual(result['rejected'],1); self.assertTrue(result['within_tolerance'])
        self.assertLess(result['accepted_range'],.03)
    def test_capacity_and_model(self):
        rows = [dict(flow=q,pressure=p) for q,p in ((4,20),(8,40),(12,60),(16,112),(20,180))]
        report = maths.capacity(rows,250)
        self.assertEqual(report['onset_flow'],20); self.assertEqual(report['suggested_flow'],12.8)
        model = maths.PressureModel(rows[:3])
        self.assertEqual(model.predict(6),30); self.assertIsNone(model.predict(20))
    def test_high_low_and_transient_gate(self):
        for pressure,expected in [(100,'pressure_high_possible_clog'),(0,'pressure_low_possible_runout_or_slip'),(40,None)]:
            gate = maths.AnomalyGate(); outputs = [gate.update(i*.1,8,pressure,40) for i in range(30)]
            self.assertEqual(outputs[-1],expected)
        gate = maths.AnomalyGate()
        for i in range(30): self.assertIsNone(gate.update(i*.1,8 if i%2 else 0,100,40))
        self.assertIsNone(gate.update(4,30,0,None))

class Command(test_pa.Command):
    def get(self,key,default=None):
        return self.params.get(key,default)
    def get_int(self,key,default=None,**limits): return int(self.get(key,default))
    def get_float(self,key,default=None,**limits): return float(self.get(key,default))

class ModuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.w = test_pa.World()
        self.w.get_start_args = lambda: {'debugoutput':'simulation'}
        self.w.load_object = lambda *args: None
        self.w.register_event_handler = lambda *args: None
        self.handlers = {}
        self.w.register_command = lambda name,handler:self.handlers.update({name:handler})
        self.w.create_gcode_command = lambda name,line,params: Command(**params)
        self.w.run_script = self.w.run_script_from_command
        self.callbacks = []
        self.w.reactor.register_callback = lambda cb:self.callbacks.append(cb)
        self.w.reactor.register_timer = lambda cb,when:cb
        self.w.reactor.unregister_timer = lambda cb:None
        self.w.reactor.NEVER = 1e30
        self.cal = test_pa.controller.BDPressureCalibrate(test_pa.Config(self.w))
        original = self.w.lookup_object
        self.w.lookup_object = lambda name,default=None: self.cal if name=='bdpressure_calibrate' else original(name,default)
        self.exp = experiments.BDPressureExperiments(test_pa.Config(self.w))
        self.exp.output = pathlib.Path(self.temp.name)
    def tearDown(self): self.temp.cleanup()
    def test_adaptive_export_preserves_pa_and_heater(self):
        self.exp.cmd_ADAPTIVE(Command(FLOWS='4,8',ACCELS='1000,2000',SOAK='0',MATERIAL='PLA'))
        self.assertEqual(self.w.pa,.042); self.assertEqual(self.w.heater.target,200)
        path = pathlib.Path(self.exp.result['file']); self.assertTrue(path.name.startswith('simulated_'))
        self.assertEqual(len(path.read_text().splitlines()),4)
        report = json.loads(path.with_suffix('.json').read_text())
        self.assertEqual(report['state'],'complete'); self.assertEqual(len(report['rows']),4)
        self.assertTrue(all(row['accepted'] for row in report['rows']))
    def test_failed_cell_never_exports_table(self):
        self.w.fail_capture = True
        with self.assertRaises(RuntimeError): self.exp.cmd_ADAPTIVE(Command(FLOWS='4,8',ACCELS='1000,2000'))
        self.assertFalse(list(self.exp.output.glob('*.txt')))
        reports = list(self.exp.output.glob('*.json')); self.assertEqual(len(reports),1)
        self.assertEqual(json.loads(reports[0].read_text())['state'],'failed')
        self.assertEqual(self.w.pa,.042); self.assertEqual(self.w.heater.target,200); self.assertFalse(self.exp.busy)
    def test_unreachable_cell_rejected_before_heating(self):
        with self.assertRaisesRegex(RuntimeError,'unreachable'):
            self.exp.cmd_ADAPTIVE(Command(FLOWS='4,25',ACCELS='500,1000'))
        self.assertEqual(self.w.heater.target,200); self.assertFalse(self.w.commands)
    def test_nonfinite_limits_rejected_before_motion(self):
        for value in ('nan','inf','1e999'):
            with self.assertRaisesRegex(RuntimeError,'finite'):
                self.handlers['BDP_PURGE_ADAPTIVE'](Command(PRESSURE_LIMIT=value))
            self.assertFalse(self.w.commands)
    def test_acceleration_limit_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'max_test_accel'):
            self.exp.cmd_ADAPTIVE(Command(FLOWS='4,8',ACCELS='1000,5000'))
        self.assertEqual(self.w.heater.target,200)
    def test_output_path_stays_in_results(self):
        for name in ('../secret','a/b','',None):
            with self.assertRaises(RuntimeError): self.exp._slug(name)
        path = self.exp._save('valid',{'a':1})
        self.assertEqual(pathlib.Path(path).parent,self.exp.output)
    def test_adaptive_purge_is_bounded(self):
        self.w.heater.target = 210
        self.exp._flow_segment = lambda *args:[dict(delta=10)]*4
        self.exp.cmd_PURGE(Command(PRESSURE_LIMIT='100',MIN_E='10',MAX_E='20'))
        self.assertEqual(self.exp.result['extruded_mm'],10)
        self.exp._flow_segment = lambda *args:[dict(delta=0)]*4
        with self.assertRaisesRegex(RuntimeError,'MAX_E'):
            self.exp.cmd_PURGE(Command(PRESSURE_LIMIT='100',MIN_E='10',MAX_E='12'))
        self.assertEqual(self.exp.result['extruded_mm'],12)
    def test_monitor_error_pause_is_scheduled(self):
        self.exp.monitor = dict(mode='pause',errors=0,reads=0)
        self.exp._monitor_poll(0)
        self.assertEqual(self.exp.monitor['errors'],1); self.assertEqual(len(self.callbacks),1)
        self.callbacks[0](0); self.assertEqual(self.w.commands[-1],'PAUSE')
    def test_active_extrusion_fault_stops_motion(self):
        def fail(*args):
            self.exp.current_flow = 8.; raise RuntimeError('sensor lost')
        decorated = experiments.stop_on_extrusion_error(fail)
        with self.assertRaises(RuntimeError): decorated(self.exp)
        self.assertIn('sensor/motion',self.w.shutdown)

if __name__=='__main__': unittest.main(verbosity=2)
