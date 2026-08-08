import unittest

import solve_stations


class SolveStationsCliTests(unittest.TestCase):
    def test_build_parser_accepts_engine_bin_override(self):
        args = solve_stations.build_parser().parse_args(
            ["--engine-bin", "/opt/rtklib/rnx2rtkp"]
        )

        self.assertEqual(args.engine_bin, "/opt/rtklib/rnx2rtkp")
