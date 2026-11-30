import unittest

from app.api.uart.presentation import decode_line, encode_command
from app.api.uart.schema import Bench, Error, Eval, Info, Inference, Labels, Periodic

INFO = """
{"type":"info","proto":2,"firmware_id":"tflm_runtime",
 "board":{"chip":"ESP32","cores":2,"cpu_freq_mhz":240},
 "baud":115200,"registered_ops":71,
 "supported_models":["sine_regression"],
 "model":{"runtime":"tflm","loaded":true,"id":"sine_regression","checksum":"0xfc8a647d"},
 "memory":{"heap_free":132616,"heap_min_free":132616,"heap_total":315776,"internal_free":209804,"stack_free":7952}}
"""

INFERENCE = """
{"type":"inference","input":"demo","task":"classification","pred":3,"label":"3","score":0.996,
 "expected":3,"correct":true,"latency_us":1830,"output":[0.0,0.996],"output_count":10,
 "memory":{"heap_free":1,"heap_min_free":1,"heap_total":2,"internal_free":1,"stack_free":1}}
"""

BENCH = """
{"type":"bench","iterations":1000,"total_us":110000,"avg_us":110.0,"min_us":105,"max_us":160,
 "fps":9090.9,"budget_ms":2000,"heap_before":0,"heap_after":0,
 "memory":{"heap_free":1,"heap_min_free":1,"heap_total":2,"internal_free":1,"stack_free":1}}
"""

EVAL = """
{"type":"eval","source":"package","model":"cnn_mnist_int8","task":"classification",
 "samples":150,"labeled":150,"correct":148,"accuracy":0.9867,"invoke_errors":0,"error_rate":0.0,
 "total_us":270000,"avg_us":1800.0,"min_us":1790,"max_us":1850,"wall_ms":300,
 "memory":{"heap_free":1,"heap_min_free":1,"heap_total":2,"internal_free":1,"stack_free":1}}
"""

ERROR = '{"type":"error","code":"crc_error","seq":7,"message":"frame crc mismatch"}'


class EncodeCommandTests(unittest.TestCase):
    def test_uart_commands_are_one_byte(self):
        for command in ("m", "i", "b", "a", "l", "p"):
            self.assertEqual(encode_command(command), command.encode("ascii"))

    def test_other_letters_are_rejected(self):
        for command in ("M", "", "mm", "x"):
            with self.assertRaises(ValueError):
                encode_command(command)


class DecodeLineTests(unittest.TestCase):
    def test_protocol_examples(self):
        info = decode_line(INFO)
        inference = decode_line(INFERENCE)
        bench = decode_line(BENCH)
        evaluation = decode_line(EVAL)
        error = decode_line(ERROR)
        self.assertIsInstance(info, Info)
        self.assertIsInstance(inference, Inference)
        self.assertIsInstance(bench, Bench)
        self.assertIsInstance(evaluation, Eval)
        self.assertIsInstance(error, Error)
        self.assertEqual(info.firmware_id, "tflm_runtime")
        self.assertEqual(inference.latency_us, 1830)
        self.assertEqual(bench.fps, 9090.9)
        self.assertEqual(evaluation.model, "cnn_mnist_int8")
        self.assertEqual(error.code, "crc_error")
        self.assertEqual(error.seq, 7)

    def test_missing_fields_stay_absent(self):
        message = decode_line(b'{"type":"bench","fps":12.5}\n')
        self.assertIsInstance(message, Bench)
        dumped = message.model_dump(exclude_unset=True)
        self.assertEqual(dumped, {"type": "bench", "fps": 12.5})
        self.assertNotIn("iterations", dumped)

    def test_labels_and_periodic_answers_are_read(self):
        labels = decode_line(b'{"type":"labels","count":3,"labels":["a","b","c"],"shown":3,"truncated":false}\r\n')
        self.assertIsInstance(labels, Labels)
        self.assertEqual(labels.labels, ["a", "b", "c"])
        periodic = decode_line(b'{"type":"periodic","enabled":false,"interval_ms":5000}\r\n')
        self.assertIsInstance(periodic, Periodic)
        self.assertIs(periodic.enabled, False)

    def test_non_json_lines_are_dropped(self):
        self.assertIsNone(decode_line(b"ets Jul 29 2019 12:21:46\r\n"))
        self.assertIsNone(decode_line(b"{not json"))
        self.assertIsNone(decode_line(b'{"type":"boot","proto":2}\n'))
        self.assertIsNone(decode_line(b'{"type":"metrics","fps":1}\n'))
