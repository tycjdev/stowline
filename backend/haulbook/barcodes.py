"""Code 128 and GS1-128 encoding (bar widths), drawn by the PDF documents."""

# Bar/space widths for values 0..105 (6 elements each) and the stop pattern (7 elements).
PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 "
    "123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 "
    "232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 "
    "313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 "
    "111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 "
    "111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 "
    "114311 411113 411311 113141 114131 311141 411131 211412 211214 211232"
).split()
STOP = "2331112"
START_B, START_C, CODE_B, CODE_C, FNC1 = 104, 105, 100, 99, 102


def _values(data: str, gs1: bool) -> list[int]:
    """Code set C for runs of 4+ digits (or the whole string when all digits), code set B otherwise."""
    vals: list[int] = []
    i, mode = 0, None

    def digits_at(k: int) -> int:
        n = 0
        while k + n < len(data) and data[k + n].isdigit():
            n += 1
        return n

    first_run = digits_at(0)
    if first_run >= 4 or (first_run == len(data) and first_run % 2 == 0 and first_run >= 2):
        vals.append(START_C)
        mode = "C"
    else:
        vals.append(START_B)
        mode = "B"
    if gs1:
        vals.append(FNC1)
    while i < len(data):
        ch = data[i]
        if ch == "\x1d":  # GS1 field separator
            vals.append(FNC1)
            i += 1
            continue
        run = digits_at(i)
        if mode == "C":
            if run >= 2:
                vals.append(int(data[i:i + 2]))
                i += 2
                continue
            vals.append(CODE_B)
            mode = "B"
        if run >= 4:
            if run % 2 == 1:  # odd run: one digit in B first
                vals.append(ord(data[i]) - 32)
                i += 1
            vals.append(CODE_C)
            mode = "C"
            continue
        code = ord(ch)
        if not 32 <= code <= 126:
            raise ValueError("Code 128 here takes printable ASCII only.")
        vals.append(code - 32)
        i += 1
    check = (vals[0] + sum(k * v for k, v in enumerate(vals[1:], 1))) % 103
    return vals + [check]


def widths(data: str, gs1: bool = False) -> list[int]:
    """Module widths, starting with a bar and alternating bar/space."""
    out: list[int] = []
    for v in _values(data, gs1):
        out.extend(int(c) for c in PATTERNS[v])
    out.extend(int(c) for c in STOP)
    return out


def gs1_data(fields: list[tuple[str, str]]) -> tuple[str, str]:
    """Element string for GS1-128 from (AI, value) pairs, and its human-readable form."""
    fixed = {"00", "01", "02", "11", "13", "15", "17", "20"}
    raw, text = "", ""
    for k, (ai, v) in enumerate(fields):
        raw += ai + v
        if ai not in fixed and k < len(fields) - 1:
            raw += "\x1d"
        text += f"({ai}){v}"
    return raw, text
