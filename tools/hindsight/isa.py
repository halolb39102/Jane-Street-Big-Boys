"""Hindsight ISA v1 tables: encoder, decoder and a small text assembler.
Written from docs/isa.md. 32-bit words, 512-word program memory."""
import re
OP = dict(STEP=0, WAIT=1, JMP=2, ALU=3, TIME=4, IO=5, CTL=6)
VAL = {'-':0, '0':1, '1':2, 'z':3, 'bit':4, 'inv':5, 'nrzi':6, 'crc':7}
ADV = dict(none=0, per=1, half=2)              # 3 = immediate
WMODE = dict(any=0, rise=1, fall=2, high=3, low=4)
COND = dict(always=0, cnt0=1, decnz=2, x0=3, y0=4, xeq=5, isreq=6, pin0=7, pin1=8, pin2=9, pin3=10,
            lin=11, mis=12, run=13, crcy=14, to=15, ev0=16, ev1=17, ev2=18, ev3=19, xlty=20, xeqy=21,
            agelt=22, txempty=23, lost=24)
ALU = dict(mov=0, add=1, sub=2, shl=3, shr=4, xor=5, **{'and':6, 'or':7})
REG = dict(X=0, Y=1, OSR=2, CNT=3, CRC=4, PER=5, PERF=6, AGE=7, GAP=8, ISR=9)
TFN = dict(adv=0, advr=1, mark=2, back=3, sync=4)
IFN = dict(pull=0, push=1, ld=2, st=3, irq=4)
CFN = dict(nop=0, halt=1, freeze=2)

class AsmError(Exception): pass

def _num(s, n, what):
    try: v = int(s, 0)
    except ValueError: raise AsmError(f"{what}: expected a number, got '{s}'")
    if not 0 <= v < (1 << n): raise AsmError(f"{what}: {v} does not fit in {n} bits")
    return v
def _w(s):
    if not re.fullmatch(r'W[0-3]', s): raise AsmError(f"expected a wire W0..W3, got '{s}'")
    return int(s[1])
def enc_tmo(n):
    """imm4 << (2*exp), rounded up; 0 means wait for ever."""
    for e in range(8):
        m = -(-n >> (2*e)) if n else 0
        if m <= 15: return (e << 4) | m
    raise AsmError(f"timeout {n} is above 245760 clocks")

def assemble(text, org=0, defs=None):
    env = dict(defs or {}); lines = []; pc = org; labels = {}
    for no, raw in enumerate(text.splitlines(), 1):
        s = raw.split(';')[0].strip()
        if not s: continue
        if s.startswith('.def'):
            _, k, v = s.split(None, 2); env.setdefault(k, str(eval(v, {}, {a: float(b) if '.' in str(b) else int(str(b), 0) for a, b in env.items()}))); continue
        m = re.match(r'(\w+):\s*', s)
        if m:
            if m[1] in labels: raise AsmError(f"line {no}: label {m[1]} defined twice")
            labels[m[1]] = pc; s = s[m.end():].strip()
            if not s: continue
        lines.append((no, pc, s)); pc += 1
    if pc > 512: raise AsmError(f"program ends at word {pc}, memory holds 512")
    out = {}
    for no, pc, s in lines:
        s2 = re.sub(r'\b([A-Za-z_]\w*)\b', lambda m: str(env[m[1]]) if m[1] in env else m[1], s)
        try: out[pc] = _enc(s2.replace(',', ' ').split(), pc, labels)
        except AsmError as e: raise AsmError(f"line {no}: {e}  [{s}]") from None
    return out

def _enc(t, pc, L):
    def lab(s):
        if s in L: return L[s]
        raise AsmError(f"unknown label '{s}'")
    op, a = t[0], t[1:]
    kv = {x.split('=')[0]: x.split('=')[1] for x in a if '=' in x}; fl = {x for x in a if '=' not in x}
    if op == 'step':
        bad = (set(kv) - {'a','b','in','adv','loop'}) | (fl - {'chk','trk','lsb'})
        if bad: raise AsmError(f"unknown field {sorted(bad)}")
        w = 0
        for f, sv, sw in (('a',26,24), ('b',21,19)):
            if f in kv:
                x, v = kv[f].split(':')
                if v not in VAL: raise AsmError(f"unknown drive value '{v}'")
                w |= VAL[v] << sv | _w(x) << sw
        if 'in' in kv: w |= 1 << 18 | _w(kv['in']) << 16
        w |= ('chk' in fl) << 15 | ('trk' in fl) << 14
        ad = kv.get('adv', 'none')
        w |= ADV[ad] << 12 if ad in ADV else 3 << 12 | _num(ad, 6, 'adv') << 6
        if 'loop' in kv: w |= 1 << 5 | _num(str(pc - lab(kv['loop'])), 4, 'loop distance') << 1
        return w | ('lsb' in fl)
    if op == 'wait':
        mode = a[0]; ws = [x for x in a[1:] if re.fullmatch(r'W[0-3]', x)]
        if not ws: raise AsmError('wait needs at least one wire')
        if mode not in WMODE: raise AsmError(f"unknown wait mode '{mode}'")
        w = OP['WAIT'] << 29 | WMODE[mode] << 22
        for x in ws: w |= 1 << (25 + _w(x))
        if 'in' in kv: w |= 1 << 21 | _w(kv['in']) << 19
        w |= ('chk' in fl) << 18 | ('lsb' in fl) << 17
        if 'tmo' in kv:
            if '->' not in a: raise AsmError("tmo needs '-> label'")
            w |= lab(a[a.index('->') + 1])
            w |= enc_tmo(int(float(kv['tmo']))) << 9
        if 'esc' in kv:                                             # esc=W3 or esc=W0W3: a change there jumps instead
            if '->' not in a or 'tmo' in kv: raise AsmError("esc needs '-> label' and cannot be combined with tmo")
            w |= lab(a[a.index('->') + 1]) | 1 << 16
            for x in re.findall(r'W\d', kv['esc']): w |= 1 << (9 + _w(x))
        return w
    if op == 'jmp':
        neg = 0; c = 'always'; imm = 0
        if len(a) > 1:
            c = a[0]
            if c[0] == '!': neg = 1; c = c[1:]
            if c not in COND: raise AsmError(f"unknown condition '{c}'")
            if len(a) == 3: imm = _num(a[1], 8, 'imm8')
        return OP['JMP'] << 29 | COND[c] << 24 | neg << 23 | imm << 15 | lab(a[-1])
    if op in ALU:
        if a[0] not in REG or REG[a[0]] > 6: raise AsmError(f"'{a[0]}' cannot be written")
        w = OP['ALU'] << 29 | ALU[op] << 26 | REG[a[0]] << 23
        if a[1] in REG: return w | REG[a[1]] << 19
        v = L[a[1]] if a[1] in L else _num(a[1], 16, 'imm16')
        return w | 1 << 18 | v
    if op == 'adv':
        if a[0] in REG: return OP['TIME'] << 29 | TFN['advr'] << 26 | REG[a[0]]
        v = round(float(a[0]) * 16)
        if not 0 <= v < 1 << 20: raise AsmError("adv out of range")
        return OP['TIME'] << 29 | v
    if op == 'mark': return OP['TIME'] << 29 | TFN['mark'] << 26
    if op == 'back': return OP['TIME'] << 29 | TFN['back'] << 26 | (1 << 25 | _num(a[0], 2, 'thread') << 23 if a else 0)
    if op == 'sync': return OP['TIME'] << 29 | TFN['sync'] << 26 | _num(a[0], 16, 'sync')
    if op in ('pull', 'push'):
        d = next((x for x in fl if re.fullmatch(r't[0-3]', x)), None)
        return OP['IO'] << 29 | IFN[op] << 26 | ('lsb' in fl) << 25 | ('x' in fl) << 24 | (4 | int(d[1]) if d else 0) << 21
    if op in ('ld', 'st'):                                        # ld X, Y, table   (address = table + Y; index is X or Y)
        if a[0] not in REG or REG[a[0]] > 6 or a[1] not in ('X', 'Y'): raise AsmError("ld/st: reg, X|Y, address")
        return OP['IO'] << 29 | IFN[op] << 26 | REG[a[0]] << 23 | REG[a[1]] << 20 | (L[a[2]] if a[2] in L else _num(a[2], 9, 'addr'))
    if op == 'irq': return OP['IO'] << 29 | IFN['irq'] << 26 | _num(a[0], 2, 'irq')
    if op == '.word': return _num(a[0], 32, '.word')
    if op in CFN: return OP['CTL'] << 29 | CFN[op] << 26
    raise AsmError(f"unknown instruction '{op}'")
