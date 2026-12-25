"""Read TLS / QUIC names with the checked OpenWrt nDPI 5.0 C ABI."""
import ctypes as c
from collections import OrderedDict


class Protocol(c.Structure):
    # ndpi_protocol, src/include/ndpi_typedefs.h (ABI 24956).
    _fields_ = [('master_app', c.c_uint16 * 2), ('stack', c.c_uint16 * 9),
                ('protocol_by_ip', c.c_uint16), ('category', c.c_int),
                ('breed', c.c_int), ('first_packet_proto', c.c_uint16 * 2),
                ('confidence', c.c_int), ('userdata', c.c_void_p), ('state', c.c_int)]


class Detector:
    def __init__(self):
        self.flows = OrderedDict()
        self.lib = c.CDLL('libndpi.so.5')
        def bind(name, result, *args):
            fn = getattr(self.lib, 'ndpi_' + name)
            fn.restype, fn.argtypes = result, args
            return fn
        ptr = c.c_void_p
        if bind('get_api_version', c.c_uint16)() != 24956:
            raise RuntimeError('unsupported nDPI ABI')
        self.module = bind('init_detection_module', ptr, ptr)(None)
        if not self.module or bind('finalize_initialization', c.c_int, ptr)(self.module):
            raise RuntimeError('nDPI initialization failed')
        self.size = bind('detection_get_sizeof_ndpi_flow_struct', c.c_uint32)()
        self.allocate = bind('calloc', ptr, c.c_size_t, c.c_size_t)
        self.release = bind('free_flow', None, ptr)
        self.inspect = bind('detection_process_packet', Protocol, ptr, ptr, ptr,
                            c.c_ushort, c.c_uint64, ptr)
        self.name = bind('get_flow_name', c.c_char_p, ptr)

    def hostname(self, key, packet, timestamp, begin):
        while self.flows:
            first = next(iter(self.flows))
            if self.flows[first][1] + 12 >= timestamp and len(self.flows) < 512:
                break
            self.release(self.flows.pop(first)[0])
        if key not in self.flows:
            if not begin:
                return ''
            flow = self.allocate(1, self.size)
            if not flow:
                raise MemoryError('nDPI flow allocation failed')
            self.flows[key] = (flow, timestamp, 0)
        flow, started, count = self.flows[key]
        self.inspect(self.module, flow, packet, len(packet), int(timestamp * 1000), None)
        name = (self.name(flow) or b'').decode('ascii', 'ignore').lower().rstrip('.')
        if name or count >= 31:
            self.release(self.flows.pop(key)[0])
        else:
            self.flows[key] = (flow, started, count + 1)
        return name
