import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cosmollm_check as c


def hw(ram, vram=0.0, unified=False):
    h = c.Hardware(ram_gb=ram, unified=unified)
    if vram:
        h.gpus = [c.Gpu("test", vram)]
    return h


class FitTests(unittest.TestCase):
    def test_small_model_fits_gpu(self):
        m = c.Model("piccolo", "x/piccolo-GGUF", 8.0)
        f = c.best_fit(m, hw(32, 12), 8192)
        self.assertEqual(f.tier, "GPU")

    def test_big_model_goes_mixed(self):
        m = c.Model("grande", "x/grande-GGUF", 32.0)
        f = c.best_fit(m, hw(32, 12), 8192)
        self.assertEqual(f.tier, "MISTO")

    def test_too_big(self):
        m = c.Model("enorme", "x/enorme-GGUF", 400.0)
        self.assertIsNone(c.best_fit(m, hw(16, 8), 8192))

    def test_cpu_only(self):
        m = c.Model("medio", "x/medio-GGUF", 7.0)
        f = c.best_fit(m, hw(16), 8192)
        self.assertEqual(f.tier, "CPU")

    def test_unified_memory(self):
        h = hw(64, unified=True)
        self.assertAlmostEqual(h.usable_ram_gb, 44.8, places=1)
        f = c.best_fit(c.Model("m", "x/m-GGUF", 32.0), h, 8192)
        self.assertEqual(f.tier, "GPU")

    def test_exact_sizes_override_estimate(self):
        m = c.Model("m", "x/m-GGUF", 10.0, sizes={"Q4_K_M": 6.0, "Q8_0": 10.5})
        qs = dict((q, gb) for q, gb, _ in m.quants())
        self.assertEqual(qs["Q4_K_M"], 6.0)

    def test_stem_matching(self):
        self.assertEqual(c.stem("gemma-4-31B-it-GGUF"), c.stem("Gemma 4 31B"))
        self.assertNotEqual(c.stem("GLM-5.3-Flash-Maya-GGUF"), c.stem("GLM-5.3"))

    def test_active_params(self):
        self.assertEqual(c.parse_active("Qwen3.5-35B-A3B"), 3.0)


if __name__ == "__main__":
    unittest.main()
