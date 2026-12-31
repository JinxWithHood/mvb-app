import unittest
from unittest import mock

import backend as b


class NetworkRetry(unittest.TestCase):
    def test_a_failed_look_is_repeated(self):
        old = dict(b._snap_net)
        try:
            b._snap_net.update(mtime=None, data=None, next=0.0)
            net = {'v': 2, 'tracks': [[[52, 11], [52, 12]]]}
            with mock.patch.object(b.os.path, 'exists', return_value=False), mock.patch.object(b, '_kv_get', side_effect=[None, net]) as kv:
                self.assertIsNone(b._snap_network())
                self.assertIsNone(b._snap_network())            # not at once again
                self.assertEqual(kv.call_count, 1)
                b._snap_net['next'] = 0
                self.assertEqual(b._snap_network(), net)
        finally:
            b._snap_net.clear()
            b._snap_net.update(old)
