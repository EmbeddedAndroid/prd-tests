#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""selftest.py: checks of the runner's result rules with fake tests (no
hardware needed): target evaluation, composite requirements, Skip and
Missing mapping with and without a board 'absent' entry, crashing and
misbehaving tests. Every product map entry must name a registered test
with arguments that test takes, every audio case a product names must be
defined by each board profile that has audio cases, and every run_last
entry must name a test and match a product requirement. Regression cases
cover run_last ordering, shell case status, the latency onset channel,
codec roles, decoder output caps, the per-test time limit, board
targets and the re-derivation tools/coverage.py applies, including
reasons a console line break cut. The CamX client rows run on a fake
client with generic log fixtures: each passes the good run and fails
the broken one it is written to catch. Exit status 1 on any mismatch."""
import glob
import inspect
import json
import os
import struct
import sys
import tempfile
import time

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOP)
from prd import core  # noqa: E402


@core.test('fake.ok')
def ok(env, v=10):
    return 'pass', 'ok', {'v': v, 'fmts': ['NV12', 'P010']}


@core.test('fake.part')
def part(env):
    return 'partial', 'part'


@core.test('fake.bad')
def bad(env):
    return 'fail', 'bad'


@core.test('fake.skip')
def skip(env):
    raise core.Skip('no sink')


@core.test('fake.missing')
def missing(env):
    raise core.Missing('no DSI connector', hw='DSI')


@core.test('fake.crash')
def crash(env):
    raise ValueError('boom')


@core.test('fake.weird')
def weird(env):
    return 'great', 'not a status'


CASES = [
    # (requirement, board absent, expected status)
    ({'test': 'fake.ok'}, {}, 'pass'),
    ({'test': 'fake.ok', 'target': {'v': 8}}, {}, 'pass'),
    ({'test': 'fake.ok', 'target': {'v': 12}}, {}, 'partial'),
    ({'test': 'fake.ok', 'target': {'v': {'min': 5, 'max': 9}}}, {}, 'partial'),
    ({'test': 'fake.ok', 'target': {'v': {'eq': 10}}}, {}, 'pass'),
    ({'test': 'fake.ok', 'target': {'fmts': ['NV12']}}, {}, 'pass'),
    ({'test': 'fake.ok', 'target': {'fmts': ['NV12', 'AR24']}}, {}, 'partial'),
    ({'test': 'fake.ok', 'target': {'other': 1}}, {}, 'partial'),
    ({'test': 'fake.ok', 'target': 'none'}, {}, 'partial'),
    ({'test': 'fake.bad', 'target': {'v': 1}}, {}, 'fail'),
    ({'test': 'fake.part'}, {}, 'partial'),
    ({'test': 'fake.skip'}, {}, 'skip'),
    ({'test': 'fake.missing'}, {}, 'fail'),
    ({'test': 'fake.missing'}, {'DSI': 'no panel fitted'}, 'skip'),
    ({'test': 'fake.crash'}, {}, 'fail'),
    ({'test': 'fake.weird'}, {}, 'fail'),
    ({'test': 'fake.nosuch'}, {}, 'fail'),
    ({'tests': [{'test': 'fake.ok'}, {'test': 'fake.ok'}]}, {}, 'pass'),
    ({'tests': [{'test': 'fake.ok'}, {'test': 'fake.bad'}]}, {}, 'fail'),
    ({'tests': [{'test': 'fake.ok'}, {'test': 'fake.skip'}]}, {}, 'partial'),
    ({'test': 'fake.ok', 'target': {'fmts': 3}}, {}, 'partial'),
    ({'tests': [{'test': 'fake.bad'}, {'test': 'fake.skip'}]}, {}, 'fail'),
    ({'tests': [{'test': 'fake.skip'}, {'test': 'fake.skip'}]}, {}, 'skip'),
    ({'tests': [{'test': 'fake.part'}, {'test': 'fake.skip'}]}, {}, 'partial'),
]


def check_maps():
    core.import_tests(TOP)
    bad = []
    boards = {os.path.basename(b): core.load_data(b) for b in glob.glob(os.path.join(TOP, 'boards', '*.yaml'))}
    for pf in sorted(glob.glob(os.path.join(TOP, 'products', '*.yaml'))):
        prod = core.load_data(pf)
        for rid, req in prod['requirements'].items():
            for part in req.get('tests') or [req]:
                fn = core.REGISTRY.get(part.get('test'))
                if fn is None:
                    bad.append('%s %s: no test %s' % (os.path.basename(pf), rid, part.get('test')))
                    continue
                params = inspect.signature(fn).parameters
                extra = [k for k in (part.get('args') or {}) if k not in params]
                need = [k for k, p in params.items() if k != 'env' and p.default is p.empty
                        and k not in (part.get('args') or {})]
                if extra or need:
                    bad.append('%s %s: %s unknown args %s, missing args %s' % (
                        os.path.basename(pf), rid, part['test'], extra, need))
                case = (part.get('args') or {}).get('case') if part['test'] == 'audio.case' else None
                for bn, b in boards.items():
                    cs = (b.get('audio') or {}).get('cases')
                    if case and cs and case not in cs:
                        bad.append('%s %s: case %s not in %s' % (os.path.basename(pf), rid, case, bn))
    import importlib.util
    spec = importlib.util.spec_from_file_location('runpy', os.path.join(TOP, 'tools', 'run.py'))
    rp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rp)
    reqs = [r for pf in glob.glob(os.path.join(TOP, 'products', '*.yaml'))
            for r in core.load_data(pf)['requirements'].values()]
    for bn, b in boards.items():
        for i, ent in enumerate(b.get('run_last') or []):
            if ent.split()[0] not in core.REGISTRY:
                bad.append('%s run_last: no test %s' % (bn, ent.split()[0]))
            elif reqs and not any(rp.disrupts({'run_last': [ent]}, r) == 0 for r in reqs):
                bad.append('%s run_last: "%s" matches no product requirement' % (bn, ent))
    for b in bad:
        print('FAIL map', b)
    print('selftest: %d product map problems' % len(bad))
    return len(bad)


@core.test('fake.slow')
def slow(env):
    import time
    time.sleep(3)
    return 'pass', 'too late'


def check_units():
    """Regression cases for logic that needs no hardware."""
    import importlib.util
    import math
    import struct
    bad = []
    spec = importlib.util.spec_from_file_location('runpy', os.path.join(TOP, 'tools', 'run.py'))
    rp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rp)
    b = {'run_last': ['audio.ssr', 'audio.case case=compress']}
    for req, want in (({'test': 'audio.case', 'args': {'case': 'compress'}}, 1),
                      ({'test': 'audio.case', 'args': {'case': 'volume'}}, None),
                      ({'tests': [{'test': 'fake.ok'}, {'test': 'audio.ssr'}]}, 0),
                      ({'test': 'fake.ok'}, None)):
        got = rp.disrupts(b, req)
        if got != want:
            bad.append('run_last %s: got %s, want %s' % (req, got, want))
    todo = [('A-1', {'test': 'audio.case', 'args': {'case': 'compress'}}), ('A-2', {'test': 'fake.ok'}),
            ('A-3', {'test': 'audio.ssr'})]
    got = [i for i, _ in rp.order(b, todo)]
    if got != ['A-2', 'A-3', 'A-1']:
        bad.append('run order: got %s, want A-2 A-3 A-1' % got)
    au = sys.modules.get('tests.audio')
    if au is not None:
        for res, want in (({'a': 'pass', 'b': 'skip'}, 'pass'), ({'a': 'pass', 'b': 'fail'}, 'fail'),
                          ({'a': 'skip'}, 'fail')):
            got = au.case_status('c', res)[0]
            if got != want:
                bad.append('case_status %s: got %s, want %s' % (res, got, want))
        # tone on channel 2 from 0.5 s, on channel 1 only in the last 0.5 s:
        # the onset after 0.5 s must be found on channel 2, not at 2 s
        rate, n = au.RATE, int(2.5 * au.RATE)
        tone = lambda i: int(8000 * math.sin(2 * math.pi * 1000 * i / rate))
        frames = [(tone(i) if i >= 2 * rate else 0, tone(i) if 0.5 * rate <= i < 1.5 * rate else 0)
                  for i in range(n)]
        st = object.__new__(au.Stream)
        st.data = bytearray(b''.join(struct.pack('<hh', *f) for f in frames))
        on, nf = st.onset(1000, 15.0, int(0.5 * rate))
        if on is None or not 0.45 * rate <= on <= 0.6 * rate:
            bad.append('onset: got frame %s, want about %d' % (on, rate // 2))
    if au is not None:
        # PipeWire: the session manager's dummy sink carries no device.id
        dump = json.dumps([
            {'type': 'PipeWire:Interface:Node', 'info': {'props': {
                'media.class': 'Audio/Sink', 'node.name': 'auto_null'}}},
            {'type': 'PipeWire:Interface:Node', 'info': {'props': {
                'media.class': 'Audio/Source', 'node.name': 'mic', 'device.id': 47}}}])
        sh0 = au.sh
        au.sh = lambda cmd, timeout=None: (0, dump)
        got = au.pw_nodes(core.Env({}))
        if got != [('Audio/Sink', 'auto_null', False), ('Audio/Source', 'mic', True)]:
            bad.append('pw_nodes: got %s' % got)
        # UCM: a board that ships a profile fails without one, else skips
        class FakeAudio:
            card, info, cfg = 0, {'id': 'c'}, {'ucm': {'verb': 'HiFi'}}
        a0, have0 = au.A, au.have
        au.A, au.have = (lambda env: FakeAudio()), (lambda tool: True)
        au.sh = lambda cmd, timeout=None: (1, 'failed to import hw:0 use case configuration -2')
        for cfg, want in (({'ucm': {'verb': 'HiFi'}}, 'fail'), ({}, 'Missing')):
            FakeAudio.cfg = cfg
            try:
                got = au.t_ucm(core.Env({}))[0]
            except core.Missing:
                got = 'Missing'
            if got != want:
                bad.append('ucm missing, profile %s: got %s, want %s' % (cfg, got, want))
        au.sh, au.A, au.have = sh0, a0, have0
    # codec roles from the formats an Iris decoder and encoder report:
    # the UBWC raw formats (Q08C, Q10C) carry the compressed flag
    from prd import v4l2

    class FakeDev:
        m2m = True

        def __init__(self, out, cap):
            self.f = {'output': out, 'capture': cap}

        def formats(self, side):
            return [(n, fl, '') for n, fl in self.f[side]]
    # a node that is not V4L2 (QUERYCAP fails) must not stay open: an fd
    # left on the CamX cam-req-mgr node makes every later CamX open fail
    fds = len(os.listdir('/proc/self/fd'))
    try:
        v4l2.Dev('/dev/null')
        bad.append('v4l2.Dev accepted /dev/null')
    except OSError:
        pass
    if len(os.listdir('/proc/self/fd')) != fds:
        bad.append('v4l2.Dev leaks the fd of a node whose QUERYCAP fails')
    dec = FakeDev([('H264', 9), ('HEVC', 9), ('VP90', 9), ('AV01', 9)],
                  [('NV12', 0), ('Q08C', 1), ('P010', 0), ('Q10C', 1)])
    enc = FakeDev([('NV12', 0), ('Q08C', 1)], [('H264', 11), ('HEVC', 11)])
    sl = FakeDev([('S264', 9)], [('NV12', 0)])
    roles = [(c['role'], c['coded']) for c in v4l2.codecs([dec, enc, sl])]
    want = [('decoder', ['H264', 'HEVC', 'VP90', 'AV01']), ('encoder', ['H264', 'HEVC']),
            ('stateless-decoder', ['S264'])]
    if roles != want:
        bad.append('codec roles: got %s' % roles)
    vi = sys.modules.get('tests.video')
    if vi is not None:
        for caps, want in (('d0.GstPad:src: caps = video/x-raw(memory:DMABuf), format=(string)DMA_DRM, '
                            'drm-format=(string)P010:0x0000000000000000, width=(int)416, height=(int)240',
                            (416, 240, 'P010:0x0000000000000000')),
                           ('d0.GstPad:src: caps = video/x-raw, format=(string)NV12, width=(int)1920, '
                            'height=(int)1080', (1920, 1080, 'NV12'))):
            got = vi.out_caps(caps, 'd')
            if got != want:
                bad.append('out_caps: got %s, want %s' % (got, want))
    if au is not None:
        # a case naming its hardware: skip only where the board lists it absent
        td, old_td = tempfile.mkdtemp(prefix='prd-selftest-td-'), au.TD
        d = os.path.join(td, 'automated', 'linux', 'probe')
        os.makedirs(d)
        with open(os.path.join(d, 'probe.yaml'), 'w') as f:
            f.write('run:\n  steps:\n  - cd automated/linux/probe; mkdir -p output; '
                    'echo "probe-x $RES" > output/result.txt\n')
        au.TD = td
        try:
            for res, absent, want in (('fail', {'hw-x': 'not fitted'}, 'skip'), ('fail', {}, 'fail'),
                                      ('pass', {'hw-x': 'not fitted'}, 'pass')):
                b = {'audio': {'cases': {'c': {'dir': 'probe', 'hw': 'hw-x', 'params': {'RES': res}}}},
                     'absent': absent}
                got = core.Runner(core.Env(b), td).call('audio.case', {'case': 'c'})[0]
                if got != want:
                    bad.append('case hw %s absent %s: got %s, want %s' % (res, absent, got, want))
        finally:
            au.TD = old_td
    cx = sys.modules.get('tests.camx')
    if cx is not None:
        cams = {'cameras': [{'id': 0, 'width': 64, 'height': 48, 'fps': 30}]}
        td = tempfile.mkdtemp(prefix='prd-selftest-camx-')
        # without CamX every case fails (skip only where the board lists camx absent)
        for b, args, want, word in (({}, {}, 'fail', 'modules.camx'),
                                    ({'absent': {'camx': 'no CamX'}}, {}, 'skip', 'no CamX'),
                                    ({'modules': {'camx': True}}, {}, 'fail', 'camx.cameras'),
                                    ({'modules': {'camx': True}, 'camx': cams}, {'camera': 5}, 'fail',
                                     'camera 5'),
                                    ({'modules': {'camx': True}, 'camx': cams}, {}, 'fail', '')):
            for t in ('camx.preview', 'camx.capture', 'camx.concurrent', 'camx.service'):
                a = args if t in ('camx.preview', 'camx.capture') else {}
                w = '' if (t == 'camx.service' and 'modules' in b) or (args and not a) else word
                got, why, _ = core.Runner(core.Env(b), td).call(t, a)
                if got != want or w not in why:
                    bad.append('%s %s %s: got %s %s, want %s' % (t, b, a, got, why[:80], want))
        if not cx.kmd_graphs():
            got, why, _ = core.Runner(core.Env({'modules': {'camx': True}}), td).call('camx.kmd', {})
            if got != 'fail' or cx.REQ_MGR_MODEL not in why:
                bad.append('camx.kmd without the driver: got %s %s' % (got, why[:80]))
        log = ('/GstPipeline:pipeline0/GstFakeSink:sink0: last-message = chain   ******* (sink0:sink) '
               '(3110400 bytes, dts: none, pts: 0:00:01.000000000, duration: 0:00:00.033333333)\n')
        log = ''.join(log.replace('01.000000000', '%012.9f' % (1 + i / 30.0)) for i in range(31)) + \
            log.replace('sink0', 'sink1')
        s = cx.parse_sinks(log)
        if sorted(s) != [0, 1] or len(s[0]) != 31 or len(s[1]) != 1 or cx.pts_fps(s[0]) != 30.0 or \
                cx.pts_fps(s[1]) != 0.0:
            bad.append('camx parse_sinks: %s' % {k: len(v) for k, v in s.items()})
        # the memory:GBM caps carry parentheses: one shell word each
        import shlex
        words = shlex.split(cx.pipeline([{'id': 0, 'width': 64, 'height': 48, 'fps': 30},
                                         {'id': 1, 'width': 32, 'height': 24, 'fps': 15}]))
        if 'video/x-raw(memory:GBM),format=NV12,width=32,height=24,framerate=15/1' not in words:
            bad.append('camx pipeline quoting: %s' % words)
        # 10 buffers in 5 s from a 30 fps camera is a starved stream, not a preview
        # so is a stream that stops after a few frames at the right rate
        slow, stall = [i / 2.0 for i in range(10)], [i / 30.0 for i in range(5)]
        if cx.rate_ok({'fps': 30}, slow, 5) or cx.rate_ok({'fps': 30}, stall, 5) or \
                not cx.rate_ok({'fps': 30}, [i / 30.0 for i in range(150)], 5):
            bad.append('camx rate_ok: 2 fps %s, stall %s' % (cx.pts_fps(slow), cx.pts_fps(stall)))
        # a service restart during a stream fails the stream
        old_sh = cx.sh
        cx.sh = lambda cmd, timeout=None: (0, '3\n') if 'NRestarts' in cmd else old_sh(cmd, timeout)
        try:
            got = cx.restarted(core.Env({}), 1, ('pass', 'ok', {}))
            same = cx.restarted(core.Env({}), 3, ('pass', 'ok', {'frames': 1}))
        finally:
            cx.sh = old_sh
        if got[0] != 'fail' or 'restarted 2 times' not in got[1] or same != ('pass', 'ok', {'frames': 1}):
            bad.append('camx restarted: %s, unchanged count %s' % (got, same))
        if cx.rate_ok({'fps': 0}, [], 5):
            bad.append('camx rate_ok: empty stream with fps 0 passed')
        flat, noisy = os.path.join(td, 'flat'), os.path.join(td, 'noisy')
        open(flat, 'wb').write(b'\x80' * 6000)
        open(noisy, 'wb').write(bytes((i * 37) % 251 for i in range(6000)))
        if cx.luma_stats(flat, 6000)[1] != 0.0 or cx.luma_stats(noisy, 6000)[1] < 2.0:
            bad.append('camx luma_stats: flat %s noisy %s' % (cx.luma_stats(flat, 6000),
                                                              cx.luma_stats(noisy, 6000)))
        # the request manager's video node has the sensor function value too
        if cx.roles([('a', 0x10001, False), ('b', 0x10001, False), ('video0', 0x10001, True),
                     ('c', 0x10008, False), ('d', 0x10013, False), ('e', 0x20001, False)]) != \
                {'sensor': 2, 'csiphy': 1, 'tfe_mc': 1}:
            bad.append('camx roles')
    dp = sys.modules.get('tests.display')
    if dp is not None:
        # every wrong encoding/range decodes CSC_RGB at least 10 levels off,
        # the right one within 1 (8-bit rounding)
        def decode(yuv, enc, full):
            kr, kb = dp.YCBCR_K[enc]
            y, cb, cr = yuv
            y, cb, cr = ((y / 255, (cb - 128) / 255, (cr - 128) / 255) if full else
                         ((y - 16) / 219, (cb - 128) / 224, (cr - 128) / 224))
            r, b = y + 2 * (1 - kr) * cr, y + 2 * (1 - kb) * cb
            g = (y - kr * r - kb * b) / (1 - kr - kb)
            return tuple(min(255, max(0, round(c * 255))) for c in (r, g, b))
        keys = [(e, f) for e in dp.YCBCR_K for f in (False, True)]
        for ek in keys:
            yuv = dp.rgb_to_ycbcr(dp.CSC_RGB, *ek)
            for dk in keys:
                err = max(abs(a - b) for a, b in zip(decode(yuv, *dk), dp.CSC_RGB))
                if (ek == dk and err > 1) or (ek != dk and err < 10):
                    bad.append('csc %s decoded as %s is %d levels off' % (ek, dk, err))
        # little-endian bytes of (R, G, B) = (0x11, 0x22, 0x33), from drm_fourcc.h
        for n, raw, want in (('XR24', b'\x33\x22\x11\x00', (0x11, 0x22, 0x33)),
                             ('XB24', b'\x11\x22\x33\x00', (0x11, 0x22, 0x33)),
                             ('RG24', b'\x33\x22\x11', (0x11, 0x22, 0x33)),
                             ('BG24', b'\x11\x22\x33', (0x11, 0x22, 0x33)),
                             ('RG16', b'\x00\xf8', (255, 0, 0)),
                             ('BG16', b'\x1f\x00', (255, 0, 0)),
                             ('AR30', b'\x00\x00\xf0\x3f', (255, 0, 0)),
                             ('RX15', b'\x00\xf8', (255, 0, 0))):
            got = dp.px_fmt({'pitch': 64, 'map': raw + bytes(64)}, 0, 0, n)
            if got != want:
                bad.append('px_fmt %s: got %s, want %s' % (n, got, want))
        # packed 4:2:2 byte order (Y0, Cb, Y1, Cr indices), drm_fourcc.h
        if dp.PACKED_YUV != {'YUYV': (0, 1, 2, 3), 'YVYU': (0, 3, 2, 1), 'UYVY': (1, 0, 3, 2),
                             'VYUY': (3, 0, 1, 2)}:
            bad.append('PACKED_YUV order %s' % dp.PACKED_YUV)
    bad += check_camx_client()
    bad += check_board_targets()
    bad += check_rederive()
    bad += check_unparsed()
    r = core.Runner(core.Env({}), tempfile.mkdtemp(prefix='prd-selftest-'))
    r.missing = 'skip'
    st_, why, _ = r.call('fake.missing', {})
    if st_ != 'skip' or not why.startswith('interface absent'):
        bad.append('missing skip product: got %s %s' % (st_, why))
    r.missing = 'fail'
    st_, why, _ = r.call('fake.slow', {}, limit=1)
    if st_ != 'fail' or 'Timeout' not in why:
        bad.append('timeout: got %s %s' % (st_, why))
    d = tempfile.mkdtemp(prefix='prd-selftest-base-')
    for ext in ('yaml', 'json'):
        with open(os.path.join(d, 'b.%s' % ext), 'w') as f:
            json.dump({'name': 'b', 'audio': {'card': 'c', 'cases': {'x': {'dir': 'a', 'params': {'P': 1}},
                                                                   'y': {'dir': 'y'}}}}, f)
        with open(os.path.join(d, 'k.%s' % ext), 'w') as f:
            json.dump({'base': 'b', 'name': 'k', 'audio': {'cases': {'x': {'dir': 'z'}}}}, f)
        got = core.load_data(os.path.join(d, 'k.%s' % ext))
        want = {'name': 'k', 'audio': {'card': 'c', 'cases': {'x': {'dir': 'z', 'params': {'P': 1}},
                                                            'y': {'dir': 'y'}}}}
        if got != want:
            bad.append('base profile (%s): got %s, want %s' % (ext, got, want))
    for x in bad:
        print('FAIL unit', x)
    print('selftest: %d unit problems' % len(bad))
    return len(bad)


# ICP firmware debug log of a run that completes its frames, and of the
# first frame stall (the OFE never ends request 1, the CDM is aborted)
FW_GOOD = ''.join('camx-hal3-test-1 [001] ..... 1%03d.000000: cam_icp_fw_dbg: %s\n' % (i, l) for i, l in enumerate(
    ['QC_IMAGE_VERSION_STRING=CICP.FW.1.0-00001'] +
    ['Responding to request %d errorType (CAMERAICP_SUCCESS)' % n for n in range(40)]))
FW_STALL = ''.join('camx-hal3-test-1 [001] ..... 1%03d.000000: cam_icp_fw_dbg: %s\n' % (i, l) for i, l in enumerate(
    ['QC_IMAGE_VERSION_STRING=CICP.FW.1.0-00001',
     'Responding to request 0 errorType (CAMERAICP_SUCCESS)',
     'ProcessHWFailure ofeScratch 0x0',
     'CDMDV:In CDMAbort: !!!Loop reach']))
SUMMARY = ('''CamX: PrintErrorSummary: ===== Error Summary =====
CamX: PrintErrorSummary: Num Unknown Frame Error : 0
CamX: PrintErrorSummary: Num Unexpected Buffer Error Notification : 1
''')


def fake_client(td, body, name='client.sh'):
    """A client script for camx.client.cmd: body runs in cwd with the
    command file as $1."""
    p = os.path.join(td, name)
    with open(p, 'w') as f:
        f.write(body)
    return 'sh %s {cmdfile}' % p


def check_camx_trace(cx, td):
    """The real Trace on a fake tracefs and debugfs: it traces in an
    instance of its own and puts every ICP's log type and level back."""
    bad = []
    top, dbg = os.path.join(td, 'tracing'), os.path.join(td, 'debug')
    inst = os.path.join(top, 'instances', cx.INSTANCE)
    os.makedirs(os.path.join(inst, 'events', cx.FW_EVENT))
    for f, v in ((os.path.join(top, 'tracing_on'), '1'), (os.path.join(top, 'buffer_size_kb'), '1408'),
                 (os.path.join(inst, 'trace'), 'fw line\n')):
        open(f, 'w').write(v)
    for i, t, l in (('icpa', '0', '2'), ('icpb', '1', '0')):
        os.makedirs(os.path.join(dbg, i))
        open(os.path.join(dbg, i, 'icp_debug_type'), 'w').write(t + '\n')
        open(os.path.join(dbg, i, 'icp_debug_lvl'), 'w').write(l + '\n')
    old = cx.TRACING, cx.CAM_DEBUGFS
    cx.TRACING, cx.CAM_DEBUGFS = (top,), dbg
    try:
        tr = cx.Trace(core.Env({'camx': {'icps': ['icpa', 'icpb', 'icpc']}}))
        on = tr.start()
        during = [open(os.path.join(dbg, i, n)).read() for i in ('icpa', 'icpb')
                  for n in ('icp_debug_type', 'icp_debug_lvl')]
        text = tr.stop()
    finally:
        cx.TRACING, cx.CAM_DEBUGFS = old
    after = [open(os.path.join(dbg, i, n)).read() for i in ('icpa', 'icpb') for n in ('icp_debug_type', 'icp_debug_lvl')]
    if on != ['icpa', 'icpb'] or during != ['1', '63', '1', '63'] or after != ['0', '2', '1', '0'] or \
            text != 'fw line\n' or open(os.path.join(top, 'tracing_on')).read() != '1' or \
            open(os.path.join(top, 'buffer_size_kb')).read() != '1408' or \
            open(os.path.join(inst, 'events', cx.FW_EVENT, 'enable')).read() != '0':
        bad.append('camx Trace: on %s during %s after %s text %r' % (on, during, after, text))
    return bad


def check_camx_client():
    """The CamX test client runner and the parsers of its logs."""
    cx = sys.modules.get('tests.camx')
    if cx is None:
        return []
    bad = []
    g, b = cx.parse_fw(FW_GOOD), cx.parse_fw(FW_STALL)
    if g != {'version': 'CICP.FW.1.0-00001', 'frames': 40, 'hw_failures': 0, 'cdm_loops': 0,
             'frame_errors': 0} or cx.fw_problems(g):
        bad.append('camx parse_fw good: %s %s' % (g, cx.fw_problems(g)))
    if b['hw_failures'] != 1 or b['cdm_loops'] != 1 or len(cx.fw_problems(b)) != 2:
        bad.append('camx parse_fw stall: %s %s' % (b, cx.fw_problems(b)))
    if cx.fw_problems(cx.parse_fw(''))[-1:] != ['no CAMERAICP_SUCCESS (no frame completed in the firmware)']:
        bad.append('camx parse_fw: an empty log is not a failure')
    if cx.parse_summary(SUMMARY) != {'unknown_frame_error': 0, 'unexpected_buffer_error_notification': 1}:
        bad.append('camx parse_summary: %s' % cx.parse_summary(SUMMARY))
    env = core.Env({'camx': {'client': {'errors_max': {'Unknown Frame Error': 0,
                                                       'Unexpected Buffer Error Notification': 0}}}})
    if cx.summary_problems(env, SUMMARY)[1] != ['Unexpected Buffer Error Notification 1 > 0'] or \
            cx.summary_problems(env, '')[1] or \
            'no "Unknown Frame Error" in the client error summary' not in \
            cx.summary_problems(env, 'Num Unexpected Shutter : 0')[1]:
        bad.append('camx summary_problems: %s' % (cx.summary_problems(env, SUMMARY)[1],))
    td = tempfile.mkdtemp(prefix='prd-selftest-camxc-')
    cwd = os.path.join(td, 'out')
    os.makedirs(cwd)
    # an old image is not the run's; one the run rewrites under the same name is
    for n in ('old.jpg', 'same.jpg'):
        open(os.path.join(cwd, n), 'w').write('x')
        os.utime(os.path.join(cwd, n), (1, 1))
    cmd = fake_client(td, 'cat "$1"; echo "V=$V"; : > a.jpg; : > same.jpg\n'
                          '[ "$V" = hang ] && sleep 30\n'
                          '[ "$V" = deaf ] && trap "" TERM && sleep 30\n'
                          '[ "$V" = killed ] && exit 137\nexit 0\n')
    prof = {'camx': {'client': {'cmd': cmd, 'cwd': cwd, 'env': {'V': 'one two'}, 'timeout': 1,
                                'commands': {'c': {'file': 'A:id=0\nQ'}}}}}
    r = cx.run_client(core.Env(prof), 'c', trace=False)
    if r.rc or [os.path.basename(f) for f in r.files] != ['a.jpg', 'same.jpg'] or 'A:id=0\nQ' not in r.log or \
            'V=one two' not in r.log or r.problems() or r.fw is not None or r.meas()['rc'] != 0:
        bad.append('camx run_client: rc %s files %s log %r' % (r.rc, r.files, r.log[:80]))
    r.cleanup()
    if os.listdir(cwd) != ['old.jpg']:
        bad.append('camx run cleanup: %s left' % os.listdir(cwd))
    # a hang is a hang whether the client takes SIGTERM, ignores it and
    # takes SIGKILL, or runs under timeout(1) and reports 137
    for v, rc in (('hang', 143), ('deaf', None), ('killed', 137)):
        prof['camx']['client']['env'] = {'V': v}
        t0 = time.time()
        r = cx.run_client(core.Env(prof), 'c', trace=False)
        p = r.problems()
        if rc is not None and r.rc != rc or not r.hung or not p or \
                not p[0].startswith('the client did not exit within 1 s') or time.time() - t0 > 5:
            bad.append('camx run_client %s: rc %s hung %s %s in %.1f s' % (v, r.rc, r.hung, p, time.time() - t0))
        r.cleanup()
    bad += check_camx_trace(cx, td)
    for b, want in (({'camx': {}}, 'camx.client.cmd'), ({'camx': {'client': {'cmd': 'no-such-client -f x'}}},
                                                        'no-such-client not on the image'),
                    ({'camx': {'client': {'cmd': 'sh'}}}, "command 'c'")):
        try:
            cx.run_client(core.Env(b), 'c')
            bad.append('camx run_client %s: no Missing' % b)
        except core.Missing as e:
            if want not in str(e) or e.hw != 'camx':
                bad.append('camx run_client %s: %s' % (b, e))
    bad += check_camx_sensors(cx, td)
    bad += check_camx_isp(cx, td)
    bad += check_camx_power(cx, td)
    bad += check_camx_client_kill(cx, td)
    bad += check_camx_client_status(cx, td)
    tr0 = cx.Trace
    cx.Trace = FakeTrace
    try:
        bad += check_camx_streams(cx, td)
        bad += check_camx_phases(cx, td)
        bad += check_camx_encode(cx, td)
    finally:
        cx.Trace = tr0
    bad += check_camx_hardware(td)
    return bad


PROBES = ('''CAM_INFO: CAM-SENSOR: cam_sensor_driver_cmd: 1001: Probe failed for sensorb slot:2, slave_addr:0x20, sensor_id:0x9
CAM_INFO: CAM-SENSOR: cam_sensor_driver_cmd: 1001: Probe success for sensora slot:2, slave_addr:0x34, sensor_id:0x5
CAM_INFO: CAM-SENSOR: cam_sensor_driver_cmd: 1001: Probe failed for sensorc slot:3, slave_addr:0x10, sensor_id:0x7
''')


def raw10(path, w, h, stride, px):
    """Write a RAW10 frame whose pixel (x, y) is px(x, y)."""
    with open(path, 'wb') as f:
        for y in range(h):
            row = bytearray()
            for x in range(0, w, 4):
                p = [px(x + i, y) & 1023 for i in range(4)]
                row += bytes([v >> 2 for v in p] + [sum((v & 3) << (2 * i) for i, v in enumerate(p))])
            f.write(bytes(row) + bytes(stride - len(row)))


def check_camx_sensors(cx, td):
    """Sensor probe, absent slot, RAW10 decoding and the raw scene checks."""
    bad = []
    if cx.probes(PROBES) != [(False, 'sensorb', 2), (True, 'sensora', 2), (False, 'sensorc', 3)]:
        bad.append('camx probes: %s' % cx.probes(PROBES))
    klog0 = cx.klog
    cx.klog = lambda since=None: PROBES
    ss = [{'connector': 'J1', 'name': 'sensora', 'slot': 2}, {'connector': 'J2', 'name': 'sensorc', 'slot': 3}]
    try:
        # a failed candidate on a slot another candidate probed is normal;
        # a slot where nothing probed fails, or skips where the board says
        # the sensor is not fitted
        for i, absent, want in ((0, {}, 'pass'), (1, {}, 'fail'), (1, {'camera-sensor-J2': 'not fitted'}, 'skip')):
            b = {'modules': {'camx': True}, 'camx': {'sensors': ss}, 'absent': absent}
            got, why, _ = core.Runner(core.Env(b), td).call('camx.sensor', {'sensor': i})
            if got != want or (want == 'skip' and 'not fitted' not in why):
                bad.append('camx.sensor %d absent %s: got %s %s, want %s' % (i, absent, got, why, want))
    finally:
        cx.klog = klog0
    w, h, stride = 64, 48, 96
    scene, zero, sat, short = (os.path.join(td, n) for n in ('scene', 'zero', 'sat', 'short'))
    raw10(scene, w, h, stride, lambda x, y: 64 + (x * 7 + y * 13) % 600)
    raw10(zero, w, h, stride, lambda x, y: 0)
    raw10(sat, w, h, stride, lambda x, y: 1023)
    raw10(short, w, h, stride, lambda x, y: 0 if y >= h - 6 else 64 + (x * 7 + y * 13) % 600)
    st = cx.raw10_stats(scene, w, h, stride)
    if cx.raw_problems(st) or st['levels'] < 16 or not 300 < st['mean'] < 400:
        bad.append('camx raw10 scene: %s %s' % (st, cx.raw_problems(st)))
    for f, word in ((zero, 'zero pixels'), (sat, 'saturated'), (short, 'not fully written')):
        p = cx.raw_problems(cx.raw10_stats(f, w, h, stride))
        if not any(word in x for x in p):
            bad.append('camx raw10 %s: %s' % (os.path.basename(f), p))
    if cx.name_size('/x/preview_w[4056]_h[3040]_id[0]_stride[6400]_slice[3040]_x.raw') != (4056, 3040):
        bad.append('camx name_size')
    # camx.raw on a client that writes two frames of the given file; the
    # orientation from the DT and from the client log
    cwd = os.path.join(td, 'raw-out')
    os.makedirs(cwd, exist_ok=True)
    cmd = fake_client(td, 'for i in 1 2; do cp "$SRC" "preview_w[64]_h[48]_id[0]_f$i.raw"; done\n'
                      '[ "$SRC" = "%s" ] && printf "\\001" >> "preview_w[64]_h[48]_id[0]_f2.raw"\n'
                      'echo "camera 0 orientation: 0"; [ -n "$ROLL" ] && echo "camera 1 orientation: $ROLL"\n'
                      '[ "$MODE" = hang ] && sleep 30\nexit 0\n' % scene)
    one, pair = r'orientation: (\d+)', r'camera (\d+) orientation: (\d+)'
    dt0 = cx.dt_rolls
    for src, roll, mode, pat, dt, test, want, word in (
            (scene, 180, '', one, {2: 0, 3: 180}, 'camx.raw', 'pass', '2 frames'),
            (zero, 180, '', one, {2: 0, 3: 180}, 'camx.raw', 'fail', 'zero pixels'),
            # frames written, then the client never exits: a fail, with the reason
            (scene, 180, 'hang', one, {2: 0, 3: 180}, 'camx.raw', 'fail', 'did not exit within 1 s'),
            (scene, 180, '', one, {2: 0, 3: 180}, 'camx.orientation', 'pass', '180'),
            (scene, 0, '', one, {2: 0, 3: 180}, 'camx.orientation', 'fail', 'profile mounts [0, 180]'),
            (scene, '', '', one, {2: 0, 3: 180}, 'camx.orientation', 'partial', '1 orientations reported for 2'),
            (scene, 90, '', one, {2: 0, 3: 180}, 'camx.orientation', 'fail', 'reports orientations [0, 90]'),
            (scene, 180, '', pair, {2: 0, 3: 180}, 'camx.orientation', 'pass', '180'),
            (scene, 0, '', pair, {2: 0, 3: 180}, 'camx.orientation', 'fail', 'camera 1 reports 0, mounted 180'),
            (scene, '', '', pair, {2: 0, 3: 180}, 'camx.orientation', 'partial', 'sensorc'),
            (scene, 180, '', one, {2: 0, 3: 0}, 'camx.orientation', 'fail', 'DT roll 0, profile 180')):
        b = {'modules': {'camx': True},
             'camx': {'client': {'cmd': cmd, 'cwd': cwd, 'env': {'SRC': src, 'ROLL': roll, 'MODE': mode},
                                 'orientation': pat, 'timeout': 1,
                                 'commands': {'raw': {'file': 'P:2', 'raw': 'preview_*'},
                                              'snapshot': {'file': 'Q'}}},
                      'sensors': [dict(ss[0], width=w, height=h, stride=stride, raw='raw', camera=0),
                                  dict(ss[1], roll=180, camera=1)]}}
        cx.dt_rolls = lambda: dt
        try:
            got, why, meas = core.Runner(core.Env(b), td).call(test, {} if 'orient' in test else {'sensor': 0})
        finally:
            cx.dt_rolls = dt0
        if got != want or word not in why or ('rc' not in meas and 'DT roll' not in word) or os.listdir(cwd):
            bad.append('%s %s roll %s %s: got %s %s, want %s (%s)' % (test, os.path.basename(src), roll, mode, got,
                                                                      why[:120], want, word))
    return bad


def jpeg(w, h, scan, thumb=(32, 24)):
    """A JPEG of w x h with an EXIF thumbnail of another size in APP1."""
    def seg(m, body):
        return bytes([0xff, m]) + struct.pack('>H', len(body) + 2) + body
    sof = lambda sw, sh: seg(0xc0, struct.pack('>BHHB', 8, sh, sw, 3) + bytes(9))
    exif = b'Exif\0\0' + b'\xff\xd8' + sof(*thumb) + b'\xff\xd9'
    return b'\xff\xd8' + seg(0xe1, exif) + seg(0xdb, bytes(65)) + sof(w, h) + seg(0xda, bytes(10)) + \
        scan + b'\xff\xd9'


class FakeTrace:
    """Trace stand-in: the firmware log of the next runs, from every
    profile ICP but those in drop."""
    log, drop = [], []

    def __init__(self, env):
        self.icps = env.cfg('camx', 'icps', default=None) or []

    def start(self):
        return [i for i in self.icps if i not in FakeTrace.drop]

    def stop(self):
        return FakeTrace.log.pop(0) if FakeTrace.log else ''


def check_camx_isp(cx, td):
    """JPEG and preview checks, and the ISP rows on a fake client and
    firmware log: a good run passes, the first frame stall fails."""
    import random
    bad = []
    rng = random.Random(1)
    noise = bytes(rng.getrandbits(8) for _ in range(4096))
    j = cx.jpeg_info(jpeg(64, 48, noise))
    if (j['width'], j['height']) != (64, 48) or j['entropy'] < 7.5:
        bad.append('camx jpeg_info (EXIF thumbnail first): %s' % j)
    for d, word in ((jpeg(64, 48, noise)[:-2], 'EOI'), (b'\x89PNG' + noise, 'SOI')):
        try:
            cx.jpeg_info(d)
            bad.append('camx jpeg_info accepted a file without %s' % word)
        except ValueError as e:
            if word not in str(e):
                bad.append('camx jpeg_info %s: %s' % (word, e))
    imgs = {}
    for n, d in (('good.jpg', jpeg(64, 48, noise)), ('flat.jpg', jpeg(64, 48, bytes(200))),
                 ('size.jpg', jpeg(32, 48, noise)),
                 ('good.yuv', bytes(rng.getrandbits(8) for _ in range(64 * 48)) + bytes([128]) * (64 * 24)),
                 ('flat.yuv', bytes([16]) * (64 * 72)),
                 ('cut.yuv', bytes(rng.getrandbits(8) for _ in range(64 * 40)) + bytes(64 * 32)),
                 ('short.yuv', bytes(100)),
                 ('green.yuv', bytes(rng.getrandbits(8) for _ in range(64 * 48)) + bytes([118]) * (64 * 24)),
                 ('tint.yuv', bytes(rng.getrandbits(8) for _ in range(64 * 48)) +
                  b''.join((bytes([100]) * 16 + bytes([128]) * 48) if r < 6 else bytes([128]) * 64
                           for r in range(24)))):
        imgs[n] = os.path.join(td, n)
        open(imgs[n], 'wb').write(d)
    for n, check, word in (('good.jpg', cx.jpeg_problems, None), ('flat.jpg', cx.jpeg_problems, 'flat'),
                           ('size.jpg', cx.jpeg_problems, 'not 64x48'), ('good.yuv', cx.nv21_problems, None),
                           ('flat.yuv', cx.nv21_problems, 'flat luma'),
                           ('cut.yuv', cx.nv21_problems, 'not fully written'),
                           ('short.yuv', cx.nv21_problems, 'bytes'), ('good.yuv', cx.color_problems, None),
                           ('green.yuv', cx.color_problems, 'colour cast'),
                           ('tint.yuv', cx.color_problems, 'local colour cast')):
        p = check(imgs[n], 64, 48)[0]
        if (word is None and p) or (word and not any(word in x for x in p)):
            bad.append('camx %s: %s' % (n, p))
    cwd = os.path.join(td, 'isp-out')
    os.makedirs(cwd, exist_ok=True)
    # MODE good writes both images, MODE stall writes none (the OFE never
    # ends the first request, so no image leaves the pipeline)
    cmd = fake_client(td, '[ "$MODE" != stall ] && cp %s snapshot_w[64]_h[48]_id[0]_x.jpg && '
                          'cp %s "preview_w[64]_h[48]_id[0]_stride[64]_slice[48]_x.yuv"\n'
                          '[ "$MODE" = nosum ] || printf "%%s" "%s"\nexit 0\n' % (
                              imgs['good.jpg'], imgs['good.yuv'], SUMMARY))
    tr0 = cx.Trace
    cx.Trace = FakeTrace
    try:
        for t in ('camx.snapshot', 'camx.yuv', 'camx.color', 'camx.isp_log'):
            for mode, fw, want in (('good', FW_GOOD, 'pass'), ('stall', FW_STALL, 'fail'),
                                   ('good', FW_STALL, 'fail'), ('good', None, 'partial')):
                b = {'modules': {'camx': True}, 'camx': {'icps': ['icp'], 'client': {
                    'cmd': cmd, 'cwd': cwd, 'env': {'MODE': mode}, 'errors_max': {'Unknown Frame Error': 0},
                    'commands': {'snapshot': {'file': 'Q', 'width': 64, 'height': 48,
                                              'jpeg': 'snapshot_*.jpg', 'yuv': 'preview_*.yuv'}}}}}
                FakeTrace.log = [fw]
                if fw is None:
                    cx.Trace = tr0
                got, why, meas = core.Runner(core.Env(b), td).call(t, {})
                cx.Trace = FakeTrace
                if got != want or os.listdir(cwd):
                    bad.append('%s %s fw %s: got %s %s, want %s' % (t, mode, (fw or 'none')[-20:], got,
                                                                    why[:160], want))
        # no error summary: partial for the firmware log row only; a
        # firmware log from fewer ICPs than the profile lists: partial
        for t, mode, drop, want, word in (('camx.isp_log', 'nosum', [], 'partial', 'no error summary'),
                                          ('camx.snapshot', 'nosum', [], 'pass', ''),
                                          ('camx.snapshot', 'good', ['icpz'], 'partial', 'no firmware log from icpz')):
            b['camx']['icps'], b['camx']['client']['env'] = ['icp', 'icpz'], {'MODE': mode}
            FakeTrace.log, FakeTrace.drop = [FW_GOOD], drop
            got, why, meas = core.Runner(core.Env(b), td).call(t, {})
            if got != want or word not in why or meas.get('rc') != 0:
                bad.append('%s %s drop %s: got %s %s, want %s' % (t, mode, drop, got, why[:160], want))
        FakeTrace.drop = []
        b['camx']['client']['commands']['snapshot']['fps'] = 30
        got, why, _ = core.Runner(core.Env(b), td).call('camx.fps', {})
        if got != 'partial' or 'camx.client.fps' not in why:
            bad.append('camx.fps without client timing: %s %s' % (got, why))
        b['camx']['client']['fps'] = r'fps: ([\d.]+)'
        got, why, _ = core.Runner(core.Env(b), td).call('camx.fps', {})
        if got != 'fail' or 'no frame rate' not in why:
            bad.append('camx.fps without a rate in the log: %s %s' % (got, why))
        # a command's own pattern stands in for a profile without one
        del b['camx']['client']['fps']
        b['camx']['client']['commands']['snapshot']['fps_re'] = r'rate ([\d.]+)'
        got, why, _ = core.Runner(core.Env(b), td).call('camx.fps', {})
        if got != 'fail' or r'rate ([\d.]+)' not in why:
            bad.append('camx.fps with the command pattern only: %s %s' % (got, why))
        del b['camx']['client']['commands']['snapshot']['fps_re']
        bad += check_camx_video(cx, td, rng)
    finally:
        cx.Trace = tr0
    return bad


def check_camx_video(cx, td, rng):
    """camx.video on a fake client: smooth frames and a clean kernel log
    pass; a frame scrambled in blocks, a CAMNOC UBWC decode error or a
    stall fail; an unreadable kernel log is partial."""
    bad = []
    w, h = 64, 48
    smooth = bytes((x + y + rng.getrandbits(2)) & 0xff for y in range(h) for x in range(w)) + \
        bytes([128]) * (w * h // 2)
    blocks = bytes(rng.getrandbits(8) for _ in range(w * h)) + bytes([128]) * (w * h // 2)
    # rows padded to a stride of 80 with noise the check must skip
    padded = b''.join(smooth[y * w:(y + 1) * w] + bytes(rng.getrandbits(8) for _ in range(16))
                      for y in range(h)) + bytes([128]) * (80 * h // 2)
    for n, d, word in (('smooth.yuv', smooth, None), ('blocks.yuv', blocks, 'roughness'),
                       ('video_w[64]_h[48]_stride[80]_slice[48]_pad.yuv', padded, None)):
        f = os.path.join(td, n)
        open(f, 'wb').write(d)
        p, m = cx.video_problems(f, w, h)
        if (word is None and (p or m['rough_max'] > 3)) or (word and not any(word in x for x in p)):
            bad.append('camx video_problems %s: %s %s' % (n, p, m))
    cwd = os.path.join(td, 'video-out')
    os.makedirs(cwd, exist_ok=True)
    cmd = fake_client(td, '[ "$MODE" = stall ] && exit 0\n'
                          'for i in 1 2 3; do cp %s "video_w[64]_h[48]_id[$i]_stride[64]_slice[48]_x.yuv"; done\n'
                          '[ "$MODE" = blocks ] && cp %s "video_w[64]_h[48]_id[0]_stride[64]_slice[48]_x.yuv"\n'
                          'exit 0\n' % (os.path.join(td, 'smooth.yuv'), os.path.join(td, 'blocks.yuv')), 'video.sh')
    dec = 'CAM_ERR: CAM-ICP: cam_ofe_cpas_cb: 56: OFE Read UBWC Decode error type=16 status=8\n'
    mk0, kl0 = cx.mark, cx.klog
    cx.mark = lambda what: 'MARK'
    try:
        for mode, klog, want, word in (('good', 'MARK\n', 'pass', 'Y roughness at most'),
                                       ('good', 'MARK\n' + dec, 'fail', 'UBWC decode'),
                                       ('good', dec + 'MARK\n', 'pass', '3 video frames'),
                                       ('blocks', 'MARK\n', 'fail', 'roughness'),
                                       ('stall', 'MARK\n', 'fail', 'no VIDEO image'),
                                       ('good', '', 'partial', 'kernel log')):
            b = {'modules': {'camx': True}, 'camx': {'icps': ['icp'], 'client': {
                'cmd': cmd, 'cwd': cwd, 'env': {'MODE': mode}, 'commands': {'video-4k': {
                    'file': 'Q', 'width': w, 'height': h, 'video': 'video_*.yuv'}}}}}
            FakeTrace.log = [FW_GOOD]
            cx.klog = lambda k=klog: k
            got, why, meas = core.Runner(core.Env(b), td).call('camx.video', {})
            if got != want or word not in why or os.listdir(cwd) or \
                    (mode == 'blocks' and not meas.get('rough_max', 0) > cx.ROUGH_MAX):
                bad.append('camx.video %s klog %r: got %s %s, want %s' % (mode, klog[-20:], got, why[:160], want))
    finally:
        cx.mark, cx.klog = mk0, kl0
    return bad


GENPD = ('''domain                          status          children        performance
    /device                         runtime status  managed by
------------------------------------------------------------------------------
cam_top_gdsc                    off-0                           0
cam_top_gdsc_b                  on                              0
''')
KLOG_ICP = ('''CAM_INFO: CAM-ICP: __load_firmware: 100: [sec-PIL] Loaded MBN firmware from disk
CAM_INFO: CAM-ICP: cam_icp_mgr_hw_open: 200: [icpa] FW download done successfully
CAM_INFO: CAM-ICP: __load_firmware: 100: [sec-PIL] Loaded MBN firmware from disk
CAM_INFO: CAM-ICP: cam_icp_mgr_hw_open: 200: [icpb] FW download done successfully
''')
KLOG_ICP_CK = ('''CAM_INFO: CAM-ICP: cam_icp_v2_download_fw: 1079: Loading Secure PIL : Y
CAM_INFO: CAM-ICP: cam_icp_v2_download_fw: 1079: Loading Secure PIL : Y
''')
FW_CK = ''.join('kworker/u32:0-12 [001] ..... 1%03d.000000: cam_icp_fw_dbg: [%s] 0 CICP_FW_E : [%s]  HFI  :'
                'QC_IMAGE_VERSION_STRING=CICP.FW.1.0-00001\n' % (i, n, n.upper()) for i, n in enumerate(
                    ['icpa', 'icpb'])) + FW_GOOD
KLOG_AUTH = ('''CAM_INFO: CAM-ICP: __load_firmware: 100: [sec-PIL] Loaded MBN firmware from disk
CAM_INFO: CAM-ICP: cam_icp_mgr_hw_open: 200: [icpa] FW download done successfully
CAM_ERR: CAM-ICP: cam_icp_v2_boot: 300: auth and reset failed rc=-5
''')


def check_camx_client_status(cx, td):
    """The client run with the request manager node held: passes on a
    non-zero exit without an image, naming the refused open, and a JPEG
    once the node is free; fails on exit 0, an image, a crash or a node
    it cannot hold; partial when the free run fails or the log does not
    show the refused open; missing without the node."""
    bad = []
    old = cx.V4L_SYSFS, cx.DEV, cx.Trace
    sysfs, dev, cwd = (os.path.join(td, d) for d in ('cs-sysfs', 'cs-dev', 'cs-out'))
    for d in (os.path.join(sysfs, 'video0'), os.path.join(sysfs, 'video3'), dev, cwd):
        os.makedirs(d, exist_ok=True)
    open(os.path.join(sysfs, 'video0', 'name'), 'w').write('msm_vfe0\n')
    open(os.path.join(dev, 'video3'), 'w').close()
    cnt, flag = os.path.join(td, 'cs-count'), os.path.join(td, 'cs-mode')
    body = ('n=$(cat {c} 2>/dev/null || echo 0); echo $((n + 1)) > {c}; m=$(cat {f})\n'
            'if [ "$n" = 0 ]; then\n'
            '  case $m in zero) exit 0 ;; img) cp {j} snapshot_w[64]_h[48]_id[0]_x.jpg; exit 0 ;;\n'
            '    imgerr) cp {j} snapshot_w[64]_h[48]_id[0]_x.jpg; exit 1 ;; crash) kill -SEGV $$ ;;\n'
            '    other) echo "no sensor"; exit 2 ;;\n'
            '    perm) echo "CSLHwInternalDefaultOpen() Open failed for Device {d} with error reason Permission denied"; exit 2 ;;\n'
            '    other1) echo "CSLHwInternalDefaultOpen() Open failed for Device {d}1 with error reason Operation already in progress"; exit 2 ;;\n'
            '    m1) echo "CSLHwInternalDefaultOpen() Open failed for Device {d} with error reason Operation already in progress"; exit 255 ;; esac\n'
            '  echo "CSLHwInternalDefaultOpen() Open failed for Device {d} with error reason Operation already in progress"\n'
            '  exit 2\n'
            'fi\n'
            '[ "$m" = nofree ] && exit 0\n'
            'cp {j} snapshot_w[64]_h[48]_id[0]_x.jpg\n').format(c=cnt, f=flag, j=os.path.join(td, 'good.jpg'), d=os.path.join(dev, 'video3'))
    b = {'modules': {'camx': True}, 'camx': {'client': {'cmd': fake_client(td, body, 'status.sh'), 'cwd': cwd,
                                                        'commands': {'snapshot': {'file': 'Q', 'width': 64,
                                                                                  'height': 48}}}}}
    cx.V4L_SYSFS, cx.DEV, cx.Trace = sysfs, dev, FakeTrace
    try:
        got, why, _ = core.Runner(core.Env(b), td).call('camx.client_status', {})
        if got != 'skip' and 'no CamX request manager' not in why:
            bad.append('camx.client_status without the node: got %s %s' % (got, why[:120]))
        open(os.path.join(sysfs, 'video3', 'name'), 'w').write('cam-req-mgr\n')
        for mode, want, word in (('err', 'pass', 'writes a JPEG'),
                                 ('zero', 'fail', 'exited 0 with the request manager busy'),
                                 ('img', 'fail', 'wrote 1 images'),
                                 ('nofree', 'partial', 'next run fails'),
                                 ('imgerr', 'fail', 'wrote 1 images'),
                                 ('crash', 'fail', 'crashed (signal 11)'),
                                 ('other', 'partial', 'does not show the refused open'),
                                 ('perm', 'partial', 'does not show the refused open'),
                                 ('other1', 'partial', 'does not show the refused open'),
                                 ('m1', 'pass', 'client rc 255')):
            open(flag, 'w').write(mode)
            if os.path.exists(cnt):
                os.unlink(cnt)
            FakeTrace.log = [FW_GOOD] * 2
            got, why, _ = core.Runner(core.Env(b), td).call('camx.client_status', {})
            if got != want or word not in why:
                bad.append('camx.client_status %s: got %s %s, want %s' % (mode, got, why[:160], want))
            if os.listdir(cwd):
                bad.append('camx.client_status %s left %s' % (mode, os.listdir(cwd)))
        os.unlink(os.path.join(dev, 'video3'))
        os.makedirs(os.path.join(dev, 'video3'))
        got, why, _ = core.Runner(core.Env(b), td).call('camx.client_status', {})
        if got != 'fail' or 'cannot open' not in why:
            bad.append('camx.client_status unopenable node: got %s %s' % (got, why[:120]))
    finally:
        cx.V4L_SYSFS, cx.DEV, cx.Trace = old
    return bad


def check_camx_client_kill(cx, td):
    """A streaming client killed with SIGKILL, then a snapshot: passes when
    every snapshot is clean, fails when the stream exits before the kill,
    a snapshot after a kill is bad, or the domain stays on."""
    bad = []
    gs0, tr0 = cx.gdsc_state, cx.Trace
    cwd = os.path.join(td, 'kill-out')
    os.makedirs(cwd, exist_ok=True)
    flag = os.path.join(td, 'kill-flag')
    body = ('grep -q W:60 "$1" && {{ [ -e {f}.early ] && exit 3; touch stream.yuv; exec sleep 30; }}\n'
            '[ -e {f}.nojpeg ] && exit 0\n'
            'cp {j} snapshot_w[64]_h[48]_id[0]_x.jpg\n').format(f=flag, j=os.path.join(td, 'good.jpg'))
    cmd = fake_client(td, body, 'kill.sh')
    b = {'modules': {'camx': True}, 'camx': {'icps': ['icpa'], 'gdsc': 'cam_top_gdsc', 'gdsc_off_s': 0,
                                             'client': {'cmd': cmd, 'cwd': cwd, 'commands': {
                                                 'snapshot': {'file': 'Q', 'width': 64, 'height': 48},
                                                 'stream': {'file': 'W:60'}}}}}
    cx.Trace = FakeTrace
    try:
        for mark, states, want, word in (
                (None, ['on', 'off'] * 2, 'pass', '2 of 2 snapshots'),
                ('early', ['off'] * 2, 'fail', 'exited with 3 before the kill'),
                ('nojpeg', ['on', 'off'] * 2, 'fail', 'run 1 of 2: no JPEG'),
                (None, ['on', 'on'], 'fail', 'still on 0 s after the kill'),
                (None, ['off'], 'fail', 'off at the kill: the client was not streaming'),
                (None, [None] * 4, 'partial', 'is not in')):
            for m in ('early', 'nojpeg'):
                if os.path.exists(flag + '.' + m):
                    os.unlink(flag + '.' + m)
            if mark:
                open(flag + '.' + mark, 'w').close()
            st = list(states)
            cx.gdsc_state = lambda env: st.pop(0) if st else 'off'
            FakeTrace.log = [FW_GOOD] * 2
            got, why, meas = core.Runner(core.Env(b), td).call('camx.client_kill', {'runs': 2, 'after': 0.5})
            if got != want or word not in why:
                bad.append('camx.client_kill %s %s: got %s %s, want %s' % (mark, states, got, why[:160], want))
            if os.listdir(cwd):
                bad.append('camx.client_kill %s left %s' % (mark, os.listdir(cwd)))
    finally:
        cx.gdsc_state, cx.Trace = gs0, tr0
    return bad


def check_camx_power(cx, td):
    """Power domain state, the power cycle rule and the ICP firmware load:
    a domain that never powers off between runs fails, and so does a
    run that stalls after clean ones."""
    bad = []
    rd0, gs0, kl0, tr0 = cx.read, cx.gdsc_state, cx.klog, cx.Trace
    cx.read = lambda path, default='': GENPD if path == cx.GENPD else rd0(path, default)
    try:
        got = [cx.gdsc_state(core.Env({'camx': {'gdsc': n}})) for n in ('cam_top_gdsc', 'cam_top_gdsc_b', 'x')]
    finally:
        cx.read = rd0
    if got != ['off', 'on', None]:
        bad.append('camx gdsc_state: %s' % got)
    cwd = os.path.join(td, 'pw-out')
    os.makedirs(cwd, exist_ok=True)
    cmd = fake_client(td, 'cp %s snapshot_w[64]_h[48]_id[0]_x.jpg; cp %s "preview_w[64]_h[48]_id[0]_x.yuv"\n' % (
        os.path.join(td, 'good.jpg'), os.path.join(td, 'good.yuv')))
    b = {'modules': {'camx': True}, 'camx': {'icps': ['icpa', 'icpb'], 'gdsc': 'cam_top_gdsc', 'gdsc_off_s': 0,
                                             'client': {'cmd': cmd, 'cwd': cwd, 'commands': {'snapshot': {
                                                 'file': 'Q', 'width': 64, 'height': 48}}}}}
    cx.Trace = FakeTrace
    try:
        for states, fws, args, want, word in (
                (['off'] * 4, [FW_GOOD] * 3, {}, 'pass', '3 of 3 runs'),
                (['off', 'on'], [FW_GOOD] * 3, {}, 'fail', 'still on 0 s after run 1'),
                (['on'], [FW_GOOD], {}, 'fail', 'before the first run'),
                (['off'] * 4, [FW_GOOD, FW_STALL, FW_GOOD], {}, 'fail', 'run 2 of 3'),
                ([None] * 4, [FW_GOOD] * 3, {}, 'partial', 'is not in'),
                (['off'] * 2, [FW_GOOD], {'runs': 1, 'boot': True}, 'pass', '1 of 1 runs')):
            st = list(states)
            cx.gdsc_state = lambda env: st.pop(0) if st else 'off'
            cx.klog = lambda since=None: ''
            FakeTrace.log = list(fws)
            got, why, meas = core.Runner(core.Env(b), td).call('camx.power', args)
            if got != want or word not in why:
                bad.append('camx.power %s %s: got %s %s, want %s' % (states, args, got, why[:160], want))
        # the first frame stall: no image, ProcessHWFailure and a CDM
        # abort in the firmware log; the run with the fix passes
        stall = fake_client(td, 'exit 0\n', 'stall.sh')
        for c, fw, states, want in ((cmd, FW_GOOD, ['off', 'off'], 'pass'), (stall, FW_STALL, ['off'], 'fail'),
                                    (cmd, FW_STALL, ['off'], 'fail'), (cmd, '', ['off'], 'fail'),
                                    (cmd, FW_GOOD, ['on'], 'fail'), (cmd, None, ['off', 'off'], 'partial')):
            st = list(states)
            cx.gdsc_state = lambda env: st.pop(0) if st else 'off'
            b['camx']['client']['cmd'] = c
            FakeTrace.log = [fw]
            cx.Trace = tr0 if fw is None else FakeTrace
            got, why, _ = core.Runner(core.Env(b), td).call('camx.first_frame', {})
            cx.Trace = FakeTrace
            if got != want:
                bad.append('camx.first_frame %s fw %r: got %s %s, want %s' % (
                    os.path.basename(c.split()[1]), (fw or '')[-30:], got, why[:160], want))
        b['camx']['client']['cmd'] = cmd
        cx.klog = lambda since=None: KLOG_ICP
        got, why, _ = core.Runner(core.Env(b), td).call('camx.power', {'runs': 1, 'boot': True})
        if got != 'partial' or 'already opened' not in why:
            bad.append('camx.power boot after an earlier open: %s %s' % (got, why))
        for log, fw, want, word in ((KLOG_ICP, FW_GOOD, 'pass', 'CICP.FW.1.0-00001'),
                                    (KLOG_ICP, '', 'partial', 'no version string'),
                                    (KLOG_ICP, None, 'partial', 'firmware log was not read'),
                                    (KLOG_AUTH, FW_GOOD, 'fail', '[icpb] FW download'),
                                    (KLOG_AUTH, FW_GOOD, 'fail', 'auth and reset failures (rc -5)'),
                                    ('', FW_GOOD, 'fail', 'not loaded through the TEE PAS'),
                                    (KLOG_ICP_CK, FW_CK, 'pass', 'CICP.FW.1.0-00001'),
                                    (KLOG_ICP_CK, FW_GOOD, 'fail', '[icpa] FW download'),
                                    (KLOG_ICP_CK, None, 'partial', 'firmware log was not read'),
                                    (KLOG_ICP_CK.replace(': Y', ': N', 1), FW_CK, 'fail',
                                     'not loaded through the TEE PAS')):
            cx.klog = lambda since=None: log
            FakeTrace.log = [fw]
            got, why, meas = core.Runner(core.Env(b), td).call('camx.icp_fw', {})
            if got != want or word not in why:
                bad.append('camx.icp_fw: got %s %s, want %s (%s)' % (got, why[:160], want, word))
        cx.klog, FakeTrace.log, FakeTrace.drop = (lambda since=None: KLOG_ICP), [FW_GOOD], ['icpb']
        got, why, meas = core.Runner(core.Env(b), td).call('camx.icp_fw', {})
        FakeTrace.drop = []
        if got != 'partial' or 'no firmware log from icpb' not in why or 'rc' not in meas:
            bad.append('camx.icp_fw with one ICP untraced: %s %s' % (got, why[:160]))
    finally:
        cx.gdsc_state, cx.klog, cx.Trace = gs0, kl0, tr0
    if os.listdir(cwd):
        bad.append('camx power runs left %s' % os.listdir(cwd))
    bad += check_camx_no_firmware(cx, td, cmd)
    return bad


def check_camx_no_firmware(cx, td, good):
    """Missing firmware: a client that fails at once with every file named
    in the kernel log after the mark passes; one that hangs (SIGTERM,
    SIGKILL or 137 from timeout(1)), succeeds or writes an image fails;
    the files are always back afterwards, files an earlier run left
    aside are put back first, and a boot that loaded the firmware
    already is partial."""
    bad = []
    fwd = os.path.join(td, 'fw')
    os.makedirs(fwd, exist_ok=True)
    fws = [os.path.join(fwd, n) for n in ('icpa.bin', 'icpb.bin')]
    for f in fws:
        open(f, 'w').write('fw')
    # the client fails while the firmware is away, works once it is back
    script = fake_client(td, '[ -e %s ] && exec sh %s\n: > client.log\n'
                             '[ "$MODE" = hang ] && sleep 30\n'
                             '[ "$MODE" = deaf ] && trap "" TERM && sleep 30\n'
                             '[ "$MODE" = killed ] && exit 137\n'
                             '[ "$MODE" = img ] && : > x.jpg\n'
                             '[ "$MODE" = ok ] && exit 0\nexit 1\n' % (fws[0], good.split()[1]), 'nofw.sh')
    cwd = os.path.join(td, 'nofw-out')
    os.makedirs(cwd, exist_ok=True)
    kl0, mk0 = cx.klog, cx.mark
    nofw = ''.join('Direct firmware load for vendor/%s failed with error -2\n' % n for n in ('icpa.bin', 'icpb.bin'))
    try:
        for mode, before, run_log, marked, aside, want, word in (
                ('fail', '', nofw, True, False, 'pass', 'next run writes a JPEG'),
                ('fail', '', nofw, True, True, 'pass', 'put back %s' % fws[1]),
                ('hang', '', nofw, True, False, 'fail', 'hung'),
                ('deaf', '', nofw, True, False, 'fail', 'hung'),
                ('killed', '', nofw, True, False, 'fail', 'hung'),
                ('ok', '', nofw, True, False, 'fail', 'exited 0'),
                ('img', '', nofw, True, False, 'fail', 'wrote 1 images'),
                ('fail', '', nofw.splitlines()[0], True, False, 'fail', 'names the missing icpb.bin'),
                ('fail', '', nofw + '------------[ cut here ]------------\n', True, False, 'fail', 'cut here'),
                ('fail', '', nofw, False, False, 'partial', 'cannot be told apart'),
                ('fail', KLOG_ICP, nofw, True, False, 'partial', 'already loaded')):
            state = []
            cx.mark = lambda what: (state.append(1), 'MARK')[1] if marked else None
            cx.klog = lambda: before + ('MARK\n' + run_log if state else '')
            if aside:
                os.rename(fws[1], fws[1] + cx.OFF)
            b = {'modules': {'camx': True}, 'camx': {'firmware': fws, 'client': {
                'cmd': script, 'cwd': cwd, 'env': {'MODE': mode}, 'timeout': 1,
                'commands': {'snapshot': {'file': 'Q', 'width': 64, 'height': 48}}}}}
            got, why, meas = core.Runner(core.Env(b), td).call('camx.no_firmware', {})
            if got != want or word not in why or (want != 'partial' and 'rc' not in meas):
                bad.append('camx.no_firmware %s: got %s %s, want %s (%s)' % (mode, got, why[:200], want, word))
            if sorted(os.listdir(fwd)) != ['icpa.bin', 'icpb.bin'] or os.listdir(cwd):
                bad.append('camx.no_firmware %s: firmware %s, images %s left' % (
                    mode, os.listdir(fwd), os.listdir(cwd)))
    finally:
        cx.klog, cx.mark = kl0, mk0
    return bad


def yuv(w, h, level, ca=128, cb=128, seed=1, px=None):
    """A 4:2:0 semi-planar frame: luma level with noise (or px(x, y)), chroma ca, cb."""
    import random
    rng = random.Random(seed)
    y = bytes(max(16, min(235, px(x, yy) if px else level + rng.randint(-20, 20)))
              for yy in range(h) for x in range(w))
    return y + bytes([ca, cb]) * (w * h // 4)


REPORTS = {'ae': r'frame:\d+ ae mode:AE MODE (\w+)', 'zsl': {'re': r'frame:\d+ ZSL mode:(\d+)', 'default': 0},
           'exposure': r'frame:\d+ exposure value = (\d+)', 'active': r'active size: (\d+) x (\d+)',
           'crop': r'frame:\d+ ZOOM:crop region\[(\d+),(\d+),(\d+),(\d+)\]'}


def camx_board(cmd, cwd, commands, env=None, **client):
    c = dict({'cmd': cmd, 'cwd': cwd, 'env': env or {}, 'reports': REPORTS, 'commands': commands}, **client)
    return {'modules': {'camx': True}, 'camx': {'icps': ['icp'], 'client': c}}


def check_camx_streams(cx, td):
    """camx.streams on a fake client: every output there and intact
    passes; a missing stream, copies, frames too close in time, a
    report missing, an 8-bit or misaligned P010 frame, a zero RAW frame
    fail; unverified is partial; P010 checks on their own."""
    bad = []
    w, h, stride = 64, 48, 80
    cwd = os.path.join(td, 'st-out')
    os.makedirs(cwd, exist_ok=True)
    src = {}
    noise = bytes(range(256)) * 40
    import random
    rng = random.Random(3)

    def p010(px):
        rows = [b''.join(struct.pack('<H', px(x, y)) for x in range(w)) for y in range(h)]
        return b''.join(rows) + struct.pack('<H', 512 << 6) * (w * h // 2)
    for n, d in (('j1', jpeg(w, h, noise)), ('j2', jpeg(w, h, noise[1:] + b'x')), ('y', yuv(w, h, 90)),
                 ('p10', p010(lambda x, y: (64 + (x * 37 + y * 11 + rng.randint(0, 3)) % 900) << 6)),
                 ('p8', p010(lambda x, y: ((x * 3 + y) % 256) << 8)),
                 ('plow', p010(lambda x, y: 64 + (x * 37 + y * 11) % 900))):
        src[n] = os.path.join(td, n + '.bin')
        open(src[n], 'wb').write(d)
    src['r'], src['r0'] = os.path.join(td, 'r.raw'), os.path.join(td, 'r0.raw')
    raw10(src['r'], w, h, stride, lambda x, y: 64 + (x * 7 + y * 13) % 600)
    raw10(src['r0'], w, h, stride, lambda x, y: 0)
    for n, word in (('p10', None), ('p8', '8-bit content'), ('plow', 'not P010')):
        p = cx.p010_problems(src[n], w, h)[0]
        if (word is None and p) or (word and not any(word in x for x in p)):
            bad.append('camx p010_problems %s: %s' % (n, p))
    outs = [{'kind': 'jpeg', 'prefix': 'snapshot', 'width': w, 'height': h, 'count': 2, 'distinct': True},
            {'kind': 'yuv', 'prefix': 'preview', 'width': w, 'height': h},
            {'kind': 'raw', 'prefix': 'Raw', 'width': w, 'height': h, 'stride': stride},
            {'kind': 'p010', 'prefix': 'video', 'width': w, 'height': h}]
    good = {'snapshot_w[64]_h[48]_id[1]_x.jpg': 'j1', 'snapshot_w[64]_h[48]_id[2]_x.jpg': 'j2',
            'preview_w[64]_h[48]_id[1]_x.yuv': 'y', 'preview_w[32]_h[48]_id[1]_x.yuv': 'y',
            'Raw_w[64]_h[48]_id[1]_x.raw': 'r', 'video_w[64]_h[48]_id[1]_x.p010': 'p10'}

    def but(**kw):
        d = dict(good)
        for k, v in kw.items():
            d = {n: (v if n.startswith(k) else f) for n, f in d.items() if not (n.startswith(k) and v is None)}
        return d
    for files, log, args, gap, want, word in (
            (good, 'frame:2 ZSL mode:1', {'report': {'zsl': 1}}, None, 'pass', '2 jpeg snapshot 64x48'),
            (good, 'frame:2 exposure value = 1', {'report': {'zsl': 0}}, None, 'pass', '1 raw Raw'),
            (good, '', {'report': {'zsl': 0}}, None, 'fail', 'reported no zsl'),
            (good, 'frame:2 ZSL mode:1', {'report': {'zsl': 0}}, None, 'fail', 'zsl reported 1, not 0'),
            (but(Raw=None), '', {}, None, 'fail', 'raw Raw 64x48: 0 frames, want 1'),
            (but(snapshot='j1'), '', {}, None, 'fail', 'copies'),
            (but(Raw='r0'), '', {}, None, 'fail', 'zero pixels'),
            (but(video='p8'), '', {}, None, 'fail', '8-bit content'),
            (good, '', {'unverified': 'the HDR merge is not measured'}, None, 'partial', 'HDR merge'),
            (good, '', {}, (10, 11), 'fail', 'frames 1.0 s apart'),
            (good, '', {}, (10, 15), 'pass', '')):
        o = [dict(x) for x in outs]
        body = ''.join('cp %s "%s"\n' % (src[f], n) for n, f in files.items())
        if gap:
            o[0]['gap_s'] = 2
            body += ''.join('touch -d @$(( $(date +%%s) + %d )) "snapshot_w[64]_h[48]_id[%d]_x.jpg"\n' % (t, i)
                            for i, t in enumerate(gap, 1))
        cmd = fake_client(td, body + 'printf "%%s\\n" "%s"\nexit 0\n' % log, 'st.sh')
        b = camx_board(cmd, cwd, {'c': {'file': 'Q', 'outputs': o}})
        FakeTrace.log = [FW_GOOD]
        got, why, meas = core.Runner(core.Env(b), td).call('camx.streams', dict(args, command='c'))
        if got != want or word not in why or os.listdir(cwd):
            bad.append('camx.streams %s %s gap %s: got %s %s, want %s (%s)' % (
                sorted(files.values()), args, gap, got, why[:220], want, word))
    b['camx']['client']['commands']['c']['outputs'] = [{'kind': 'gif', 'prefix': 'x', 'width': 1, 'height': 1}]
    got, why, _ = core.Runner(core.Env(b), td).call('camx.streams', {'command': 'c'})
    if got != 'fail' or 'known kinds' not in why:
        bad.append('camx.streams with an unknown output kind: %s %s' % (got, why))
    return bad


def staged(td, name, frames, log=''):
    """A fake client that copies frames ({file name: path}) into its cwd
    and prints log; returns its camx.client.cmd."""
    body = ''.join('cp %s "%s"\n' % (src, n) for n, src in frames.items())
    return fake_client(td, body + 'printf "%%s\\n" "%s"\nexit 0\n' % log, name)


def check_camx_phases(cx, td):
    """camx.phases and camx.zoom on fake clients: a control that moves the
    frames the way the row expects passes; no change, a frame left out,
    a report missing or wrong, or a low frame rate fails."""
    bad = []
    w, h = 64, 48
    cwd = os.path.join(td, 'ph-out')
    os.makedirs(cwd, exist_ok=True)
    src = {}
    for n, d in (('l50', yuv(w, h, 50)), ('l80', yuv(w, h, 80)), ('l82', yuv(w, h, 82, seed=2)),
                 ('l120', yuv(w, h, 120)), ('warm', yuv(w, h, 80, 136, 120)), ('grey', yuv(w, h, 80, 130, 126)),
                 ('cast', yuv(w, h, 80, 160, 100))):
        src[n] = os.path.join(td, n + '.yuv')
        open(src[n], 'wb').write(d)
    noise = bytes(range(256)) * 40
    for n, q in (('q2', 2), ('q6', 6)):
        src[n] = os.path.join(td, n + '.jpg')
        open(src[n], 'wb').write(jpeg(w, h, noise).replace(b'\xff\xdb\x00\x43' + bytes(65),
                                                          b'\xff\xdb\x00\x43\x00' + bytes([q]) * 64))

    def pv(i):
        return 'preview_w[64]_h[48]_id[%d]_stride[64]_slice[48]_x.yuv' % i
    for frames, log, args, phases, want, word in (
            (['l80', 'l80', 'l120', 'l120', 'l50', 'l50'], 'frame:3 ae mode:AE MODE ON',
             {'expect': ['up', 'down'], 'step': 1.15, 'bounds': [25, 200], 'report': {'ae': 'ON'}}, 3, 'pass',
             'luma by phase'),
            (['l80', 'l80', 'l82', 'l82', 'l50', 'l50'], 'frame:3 ae mode:AE MODE ON',
             {'expect': ['up', 'down'], 'step': 1.15}, 3, 'fail', 'not up'),
            (['l80', 'l80', 'l120', 'l120', 'l50'], '', {'expect': ['up', 'down']}, 3, 'fail', '5 images'),
            (['l80', 'l120'], '', {'expect': ['up'], 'report': {'ae': 'OFF'}}, 2, 'fail', 'reported no ae'),
            (['l80', 'l120'], 'frame:9 ae mode:AE MODE ON', {'expect': ['up'], 'report': {'ae': 'OFF'}}, 2,
             'fail', 'ae reported ON, not OFF'),
            (['l80', 'l120'], 'frame:2 exposure value = 29900000', {'expect': ['up'],
                                                                      'report': {'exposure': 30000000}}, 2,
             'pass', ''),
            (['l80', 'l120'], 'PROFILE_PREVIEW_FRAMES_PER_SECOND: 12.0', {'expect': ['up'], 'fps': 27}, 2, 'fail',
             'fps 12.00 below 27'),
            (['l80', 'l120'], 'PROFILE_PREVIEW_FRAMES_PER_SECOND: 29.9', {'expect': ['up'], 'fps': 27}, 2, 'pass',
             ''),
            (['l80', 'warm'], '', {'stat': 'chroma', 'expect': ['moves']}, 2, 'pass', ''),
            (['l80', 'l82'], '', {'stat': 'chroma', 'expect': ['moves']}, 2, 'fail', 'not moves'),
            (['grey'], '', {'stat': 'grey', 'bounds': [0, 20]}, 1, 'pass', ''),
            (['cast'], '', {'stat': 'grey', 'bounds': [0, 20]}, 1, 'fail', 'outside [0, 20]'),
            (['q2', 'q6'], '', {'stat': 'dqt', 'expect': ['up'], 'step': 1.5}, 2, 'pass', 'dqt by phase [128.0, 384.0]'),
            (['q2', 'q2'], '', {'stat': 'dqt', 'expect': ['up'], 'step': 1.5}, 2, 'fail', 'not up')):
        names = {(('snapshot_w[64]_h[48]_id[%d]_x.jpg' % i) if f.startswith('q') else pv(i)): src[f]
                 for i, f in enumerate(frames)}
        b = camx_board(staged(td, 'ph.sh', names, log), cwd, {'c': {'file': 'Q', 'width': w, 'height': h,
                                                                   'phases': phases}},
                       fps=r'PROFILE_PREVIEW_FRAMES_PER_SECOND: ([\d.]+)')
        FakeTrace.log = [FW_GOOD]
        got, why, meas = core.Runner(core.Env(b), td).call('camx.phases', dict(args, command='c'))
        if got != want or word not in why or os.listdir(cwd):
            bad.append('camx.phases %s %s: got %s %s, want %s (%s)' % (frames, args, got, why[:200], want, word))
    # a row naming a report the profile does not give fails as missing
    b['camx']['client']['reports'] = {}
    got, why, _ = core.Runner(core.Env(b), td).call('camx.phases', {'command': 'c', 'expect': ['up'],
                                                                    'report': {'ae': 'ON'}})
    if got != 'fail' or "report 'ae'" not in why:
        bad.append('camx.phases without the report in the profile: %s %s' % (got, why))
    # zoom: the zoomed frame is the centre of the one before, pixel doubled
    def pat(x, y):
        return 40 + 4 * x + 3 * y + 60 * ((x // 5 + y // 7) % 2)
    before = yuv(w, h, 0, px=pat)
    zoomed = yuv(w, h, 0, px=lambda x, y: pat(16 + x // 2, 12 + y // 2))
    flat = yuv(w, h, 0, px=lambda x, y: 98 + 6 * (x % 2))
    for n, d in (('zb', before), ('zz', zoomed), ('zf', flat)):
        src[n] = os.path.join(td, n + '.yuv')
        open(src[n], 'wb').write(d)
    ok = 'active size: 4000 x 3000, cropRegion:[1000,750,2000,1500]\nframe:9 ZOOM:crop region[1000,750,2000,1500]'
    for frames, log, want, word in ((['zb', 'zz'], ok, 'pass', 'crop [1000, 750, 2000, 1500]'),
                                    (['zb', 'zb'], ok, 'fail', 'no better than the whole'),
                                    (['zb', 'zz'], ok.replace('[1000,750,2000,1500]', '[0,0,4000,3000]'), 'fail',
                                     'not 1/2 of the 4000x3000'),
                                    (['zb', 'zz'], ok.replace('750,2000', '0,2000'), 'fail', 'not centred'),
                                    (['zb', 'zz'], '', 'fail', 'reported no active'),
                                    (['zf', 'zf'], ok, 'partial', 'too little structure')):
        b = camx_board(staged(td, 'zoom.sh', {pv(i): src[f] for i, f in enumerate(frames)}, log), cwd,
                       {'zoom': {'file': 'Q', 'width': w, 'height': h, 'phases': 2}})
        FakeTrace.log = [FW_GOOD]
        got, why, meas = core.Runner(core.Env(b), td).call('camx.zoom', {})
        if got != want or word not in why or os.listdir(cwd):
            bad.append('camx.zoom %s %r: got %s %s, want %s (%s)' % (frames, log[-30:], got, why[:200], want, word))
    return bad


def check_camx_hardware(td):
    """camx.hardware skips where the board lists the hardware absent and
    fails where it does not."""
    bad = []
    for absent, want in (({'camera-flash': 'no flash'}, 'skip'), ({}, 'fail')):
        got, why, _ = core.Runner(core.Env({'modules': {'camx': True}, 'absent': absent}), td).call(
            'camx.hardware', {'feature': 'CamX LED flash', 'hw': 'camera-flash'})
        if got != want or 'needs camera-flash' not in why:
            bad.append('camx.hardware absent %s: %s %s' % (absent, got, why))
    return bad


class FakeVideo:
    def find(self, role, codec=None):
        return {}

    def element(self, role, codec):
        return 'fake' + role[:3]


def check_camx_encode(cx, td):
    """camx.video_encode with a fake codec: frames that encode and decode
    back are partial (encoded after the capture, never a pass); a frame
    short of the decode, a low frame rate or a scrambled frame fail."""
    import importlib
    tv = importlib.import_module('tests.video')
    bad = []
    w, h = 64, 48
    cwd = os.path.join(td, 'enc-out')
    os.makedirs(cwd, exist_ok=True)
    smooth = os.path.join(td, 'enc-smooth.yuv')
    open(smooth, 'wb').write(yuv(w, h, 0, px=lambda x, y: 60 + x + y))
    v0, g0 = tv.V, tv.gst
    state = {}

    def gst(log, pipeline, timeout=120):
        import re
        m = re.search(r'filesink location=(\S+)', pipeline)
        if m:
            open(m.group(1), 'wb').write(b'mp4')
            return 0, ''
        return 0, 'last-message = chain\n' * state['frames'] + \
            'fakedec0.GstPad:src: caps = video/x-raw, format=(string)NV12, width=(int)64, height=(int)48\n'
    tv.V, tv.gst = (lambda env: FakeVideo()), gst
    try:
        for n, fps, dec, want, word in ((3, '29.9', 3, 'partial', 'not live'), (3, '29.9', 2, 'fail', '2 of 3 frames'),
                                        (3, '20.0', 3, 'fail', 'below 90% of 30'), (1, '29.9', 1, 'fail', 'want at least 2')):
            state['frames'] = dec
            body = ''.join('cp %s "video_w[64]_h[48]_id[%d]_x.yuv"\n' % (smooth, i) for i in range(n))
            cmd = fake_client(td, body + 'echo "PROFILE_VIDEO_FRAMES_PER_SECOND: %s"\nexit 0\n' % fps, 'enc.sh')
            b = camx_board(cmd, cwd, {'e': {'file': 'Q', 'width': w, 'height': h, 'fps': 30,
                                            'fps_re': r'PROFILE_VIDEO_FRAMES_PER_SECOND: ([\d.]+)'}})
            FakeTrace.log = [FW_GOOD]
            got, why, meas = core.Runner(core.Env(b), td).call('camx.video_encode', {'command': 'e'})
            if got != want or word not in why or os.listdir(cwd):
                bad.append('camx.video_encode %d frames fps %s dec %d: got %s %s, want %s (%s)' % (
                    n, fps, dec, got, why[:200], want, word))
    finally:
        tv.V, tv.gst = v0, g0
    return bad


def run_one(req, board, missing, rid='R-1'):
    r = core.Runner(core.Env(board), tempfile.mkdtemp(prefix='prd-selftest-'))
    r.missing = missing
    r.requirement(rid, req)
    r.done()
    return json.loads(open(os.path.join(r.outdir, 'results.jsonl')).read())


def check_board_targets():
    """A board's targets.<ID> replaces the row's target, for that ID only."""
    bad = []
    got = run_one({'test': 'fake.ok', 'target': {'v': 8}}, {'targets': {'R-1': {'v': 12}}}, 'fail')
    if got['status'] != 'partial':
        bad.append('board target does not override the row target: %s' % got)
    got = run_one({'test': 'fake.ok'}, {'targets': {'R-2': {'v': 12}}}, 'fail')
    if got['status'] != 'pass':
        bad.append('board target of another row applied: %s' % got)
    return bad


def check_rederive():
    """tools/coverage.py re-derives a requirement's result from the row
    result recorded under "missing: skip": as_missing_fail, then settle
    with the map's target (only for a row run without one), must give
    what a run under the default policy with that target gives."""
    bad = []
    extra = [({'tests': [{'test': 'fake.ok'}, {'test': 'fake.missing'}]}, {}),
             ({'tests': [{'test': 'fake.missing'}, {'test': 'fake.skip'}]}, {}),
             ({'tests': [{'test': 'fake.missing'}, {'test': 'fake.missing'}]}, {'DSI': 'x'}),
             ({'tests': [{'test': 'fake.ok'}, {'test': 'fake.ok'}], 'target': {'w': 1}}, {}),
             ({'tests': [{'test': 'fake.ok'}, {'test': 'fake.ok'}], 'target': 'none'}, {}),
             ({'tests': [{'test': 'fake.ok'}, {'test': 'fake.missing'}], 'target': 'none'}, {})]
    for req, absent in [c[:2] for c in CASES] + extra:
        tests = [p['test'] for p in req.get('tests') or [req]]
        for target in ([req['target']] if 'target' in req else [None, 'none', {'v': 12}]):
            row = req
            dev = run_one(row, {'absent': absent}, 'skip')
            st, why = core.as_missing_fail(tests, dev['status'], dev['reason'])
            if 'target' not in req:
                st, why = core.settle(st, why, dev['meas'], target)
            ref = run_one(dict(row, target=target), {'absent': absent}, 'fail')
            if (st, why) != (ref['status'], ref['reason']):
                bad.append('re-derive %s target %r: got %s %r, want %s %r' % (
                    req, target, st, why, ref['status'], ref['reason']))
    return bad


def check_unparsed():
    """coverage.py refuses a LAVA reason a console line break cut inside
    the part separator or the "interface absent: " prefix."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('cov', os.path.join(TOP, 'tools', 'coverage.py'))
    cov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cov)
    bad = []
    one = {'test': 'fake.missing'}
    two = {'tests': [{'test': 'fake.ok'}, {'test': 'fake.missing'}]}
    for row, res in ((one, ('skip', 'interface ab | sent: no DSI connector', {})),
                     (two, ('partial', 'fake.ok pass: ok | | | fake.missing skip: x', {})),
                     (two, ('partial', 'fake.ok pass: ok || fake.missing skip: interface | absent: x', {})),
                     (two, ('skip', 'fake.ok skip: interface absent: y || fake.missing skip: interface | absent: x',
                            {}))):
        st = cov.derive(row, res, {}, 'fail')[0]
        if st != 'unparsed':
            bad.append('coverage of a cut reason %r: %s, want unparsed' % (res[1], st))
    st = cov.derive(one, ('skip', 'interface absent: no DSI connector', {}), {}, 'fail')[0]
    if st != 'fail':
        bad.append('coverage of an absent interface: %s, want fail' % st)
    return bad


def main():
    fails = check_maps()
    fails += check_units()
    out = tempfile.mkdtemp(prefix='prd-selftest-')
    for i, (req, absent, want) in enumerate(CASES):
        r = core.Runner(core.Env({'absent': absent}), out)
        r.requirement('T-%02d' % i, req)
        r.done()
        got = json.loads(open(os.path.join(out, 'results.jsonl')).read())['status']
        lava = open(os.path.join(out, 'result.txt')).read().split()[1]
        good = got == want and lava == core.LAVA[want]
        fails += not good
        print('%s T-%02d %s: got %s (LAVA %s), want %s' % ('ok  ' if good else 'FAIL', i, req, got,
                                                          lava, want))
    print('selftest: %d failures over %d result cases and the maps' % (fails, len(CASES)))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
