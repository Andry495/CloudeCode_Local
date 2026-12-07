import unittest

from cloudecode.model_select import MAX_FILE, choose_model, load_catalog, runtime_bytes


class ModelSelectTests(unittest.TestCase):
    def test_single_uncensored_model(self):
        catalog = load_catalog()
        self.assertEqual(len(catalog), 1)
        item = catalog[0]
        self.assertEqual(item["id"], "qwen36-35b-a3b")
        self.assertEqual(item["restrictions"], "abliterated")
        self.assertLessEqual(item["bytes"], MAX_FILE)
        self.assertTrue(item["file"].endswith("IQ4_XS.gguf"))

    def test_always_the_same_model(self):
        present = {"qwen36-35b-a3b"}
        for memory, gpu, cuda in (
            ((24, 2.2), ("", 0), False),
            ((24, 16), ("", 0), False),
            ((64, 40), ("RTX", 32 * 1024**3), True),
        ):
            choice = choose_model(memory=memory, gpu=gpu, present=present, cuda=cuda)
            self.assertEqual(choice.entry["id"], "qwen36-35b-a3b")
            self.assertTrue(choice.present)

    def test_cpu_when_no_cuda(self):
        choice = choose_model(memory=(24, 16), gpu=("", 0), present={"qwen36-35b-a3b"}, cuda=False)
        self.assertEqual(choice.device, "cpu")
        self.assertGreater(runtime_bytes(choice.entry), choice.entry["bytes"])

    def test_gpu_when_card_is_large_enough(self):
        choice = choose_model(memory=(64, 40), gpu=("RTX", 32 * 1024**3), present={"qwen36-35b-a3b"}, cuda=True)
        self.assertEqual(choice.device, "gpu")

    def test_missing_file_is_reported(self):
        choice = choose_model(memory=(24, 16), gpu=("", 0), present=set(), cuda=False)
        self.assertFalse(choice.present)
        self.assertIn("Сloud_Code", choice.reason)


if __name__ == "__main__":
    unittest.main()
