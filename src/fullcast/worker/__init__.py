"""The GPU worker. Runs inside the engine container, except ``protocol``, shared with the host.

The host may import ``fullcast.worker.protocol`` only: the other modules may need GPU
libraries and are imported by the container alone.
"""
