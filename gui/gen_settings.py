#!/usr/bin/env python3
"""从固件 Setup 模块（PlatformSetupDxe.pe）的真实表单生成设置表 build/settings_data.c。

新界面"高级模式"不做表单解释器，而是把固件里主画面表单的设置项固化成一张静态表：
每个设置项对应 OemConfig 变量里的一个字节（偏移、选项文字和取值、默认值、标志、显示条件）都从表单里读，
不靠手抄。分类、说明文字、风险提示是我手写的，写在下面的 ANN 里，按偏移和表单数据合并。

规则：
  - 表单里出现、但 ANN 里没有的 OemConfig 设置项 → 报错停下（新出现的项必须有人看过再放进去）。
  - ANN 里有、表单里没有的偏移 → 报错停下。
  - 没有标题、恒隐藏的内部状态字节（原界面不显示）不进表：整块写回时原样保留。

同时把真机 NVRAM 读数里提取的 OemConfig（data/oemconfig_live.bin）转成 build/oemconfig_ref.c，
供模拟环境（QEMU，没有这个变量）当参考数据用；真机上只认 NVRAM 里的真实变量。

用法: gen_settings.py [PlatformSetupDxe.pe]        由 build.sh 调用，只需要标准库，可以加 -I 跑
"""
import importlib.util
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_PE = os.path.join(ROOT, "fw121_live", "mods", "PlatformSetupDxe.pe")
MAIN_FORMSET = "af5b0619-4d15-404b-8ee0-318e05761279"      # 主画面表单集（ Setup 里真正能改的那一页）
MAIN_FORM = 0x0001
OEMCONFIG_GUID = "42927b59-58fc-41be-8f59-d17c021a7013"

# 问题头 Flags（edk2-stable201903 UefiInternalFormRepresentation.h）
QF_READ_ONLY, QF_CALLBACK, QF_RESET_REQUIRED = 0x01, 0x04, 0x10
COND_KIND = {0x0A: "SUPPRESS", 0x19: "GRAY", 0x1E: "DISABLE"}     # 条件作用域（会包住里面的问题）
EXPR_OPS = {0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x46, 0x47, 0x51, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x38, 0x39, 0x5F}
NUMERIC_SIZE = {0: 1, 1: 2, 2: 4, 3: 8}
TYPESIZE = {0: 1, 1: 2, 2: 4, 3: 8}                      # 选项值的 EFI_IFR_TYPE → 字节数

CATS = ["security", "boot", "advanced", "power", "system"]
CAT_NAMES_ZH = {"security": "安全", "boot": "启动", "advanced": "高级", "power": "电源", "system": "系统"}

# 有标题、但在原界面恒隐藏的设置项：当作内部状态字节，不进表（整块写回时原样保留）。理由写在值里。
SKIP = {0x3AF: "第二个安全芯片开关（多一个 打开=4 的模式），原界面恒隐藏"}

# 手写标注：偏移 → 分类、说明、风险（取值 → 确认框文字；这个取值被选中时先弹确认框，取消则不改）
ANN = {
    0x39e: dict(cat="security", desc="只允许经过签名的引导程序启动",
                risk={1: "现有系统是在安全启动关闭的状态下装的，打开后可能无法启动。确定要打开吗？"}),
    0x3a0: dict(cat="security", desc="TPM 安全芯片的开关"),
    0x3a1: dict(cat="security", desc="机箱被打开时记录侵入状态", callback=1),
    0x3a3: dict(cat="security", desc="禁止刷入比当前版本更旧的固件",
                risk={1: "打开后将无法再刷入更旧的固件。确定要打开吗？"}),
    0x3a2: dict(cat="security", desc="", readonly=1),
    0x39d: dict(cat="boot", desc="只允许从内置硬盘启动，其它设备一律忽略",
                risk={1: "打开后将无法从 U 盘或网络启动，做维护之前得先把它关掉。确定要打开吗？"}),
    0x3a6: dict(cat="boot", desc="所有 USB 端口的总开关",
                risk={0: "关闭后 USB 键盘和鼠标全部失效，这台机器没有 PS/2 接口，将无法再进设置界面，"
                         "只能拆机清除 CMOS 恢复。确定要关闭吗？"}),
    0x3a7: dict(cat="boot", desc="是否允许从硬盘引导",
                risk={0: "关闭后将无法从内置硬盘启动系统。确定要关闭吗？"}),
    0x3a8: dict(cat="boot", desc="是否允许从网络（PXE）启动"),
    0x3b4: dict(cat="boot", desc="板载网卡的开关（系统里也随之消失或出现）",
                risk={1: "关闭后系统里也看不到网卡。确定要关闭吗？"}),
    0x3b5: dict(cat="boot", desc="有多块硬盘时优先从板载硬盘启动"),
    0x3b3: dict(cat="boot", desc="启动阶段只初始化 USB 键盘、鼠标和光驱"),
    0x3ab: dict(cat="boot", desc="允许通过局域网唤醒（WoL）"),
    0x3a5: dict(cat="advanced", desc="主显示输出：集显 / 独显 / 双显",
                risk={0: "改错会黑屏，显示器接在哪块显卡上并未确认；黑屏后只能拆机清除 CMOS 恢复。确定要改成集显吗？",
                      1: "改错会黑屏，显示器接在哪块显卡上并未确认；黑屏后只能拆机清除 CMOS 恢复。确定要改成独显吗？",
                      2: "改错会黑屏，显示器接在哪块显卡上并未确认；黑屏后只能拆机清除 CMOS 恢复。确定要改成双显吗？"}),
    0x3a9: dict(cat="advanced", desc="板载声卡的开关"),
    0x3aa: dict(cat="advanced", desc="刷 BIOS 时保留现有设置"),
    0x0B7: dict(cat="power", desc="接通电源后：自动开机 / 恢复断电前状态 / 保持关机"),
    0x399: dict(cat="system", desc="原 Setup 界面的语言（本界面固定为简体中文）"),
}


def load_ifr_dump():
    spec = importlib.util.spec_from_file_location("ifr_dump", os.path.join(ROOT, "tools", "ifr_dump.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def clean(s):
    """去掉百敖字符串里的 U+FFF0/U+FFF1 高亮标记。"""
    return s.replace("\ufff0", "").replace("\ufff1", "").strip()


def guid_str(b):
    d1, d2, d3 = struct.unpack_from("<IHH", b, 0)
    return "%08x-%04x-%04x-%s-%s" % (d1, d2, d3, b[8:10].hex(), b[10:16].hex())


def const_of(expr):
    """常量表达式 → True/False；否则 None。expr = [(op, arg), ...]"""
    if not expr:
        return None
    val = None
    for op, arg in expr:
        if op == 0x46:
            val = True
        elif op == 0x47:
            val = False
        elif op == 0x17:
            val = None if val is None else (not val)
        else:
            return None
    return val


def expr_str(expr, titles):
    """把表达式写成人能读的形式，给生成的 C 注释用。"""
    out = []
    for op, arg in expr:
        if op == 0x46:
            out.append("TRUE")
        elif op == 0x47:
            out.append("FALSE")
        elif op == 0x17:
            out.append("NOT")
        elif op == 0x16:
            out.append("OR")
        elif op == 0x15:
            out.append("AND")
        elif op == 0x12:
            qid, vals = arg
            out.append("q%d(%s)==%s" % (qid, titles.get(qid, "") or "?", "/".join(str(v) for v in vals)))
        else:
            out.append("op%02x" % op)
    return " ".join(out)


QUESTIONS = {0x05, 0x06, 0x07, 0x08, 0x0C, 0x0F, 0x1A, 0x1B, 0x1C, 0x23}   # 带问题头的操作码


def walk_form(d, off, ln):
    """遍历一个表单包。返回 (varstores, questions)：
    varstores[id] = (name, guid, size, attrs)；questions = 按出现顺序的问题列表，每个带 conds（外层条件作用域）。

    这套固件的表单是老式编码：字符串编号是 u16（不是标准文档里的 u32）。字段布局照 tools/ifr_dump.py 里
    已和真机对得上的解析：问题头 = 操作码头(2) + Prompt u16 + Help u16 + QuestionId u16 + VarStoreId u16 +
    VarOffset u16 + Flags u8。"""
    p, end = off + 4, off + ln          # 包头 4 字节之后第一个操作码就是 FORM_SET
    scope = []                          # 每项 [条件种类或 0, 表达式列表, 还在收表达式吗]
    varstores, questions = {}, []
    cur = None                          # 正在收集选项/默认值的问题
    while p < end:
        code = d[p]
        length = d[p + 1] & 0x7F
        scoped = bool(d[p + 1] & 0x80)
        if length < 2 or p + length > end:
            raise SystemExit("表单包损坏：操作码 0x%02x @0x%x 长度 %d" % (code, p, length))
        if code == 0x26:                # VARSTORE（EFI 变量存储）：Id u16、GUID、属性 u32、大小 u16、ASCII 名字
            vid = struct.unpack_from("<H", d, p + 2)[0]
            guid = guid_str(d[p + 4:p + 20])
            attrs = struct.unpack_from("<I", d, p + 20)[0]      # 变量属性（0x7 = NV|BS|RT）
            size = struct.unpack_from("<H", d, p + 24)[0]
            name = d[p + 26:p + length].split(b"\0")[0].decode("ascii", "replace")
            varstores[vid] = (name, guid, size, attrs)
        elif code == 0x29:              # END：退出一层作用域
            if scope:
                scope.pop()
            cur = None
        elif code in QUESTIONS:
            for sc in scope:            # 遇到问题，外层条件作用域的表达式已经收完
                sc[2] = False
            prompt, _help = struct.unpack_from("<HH", d, p + 2)
            qid, vs, vinfo = struct.unpack_from("<HHH", d, p + 6)
            cur = dict(op=code, off=p, prompt=prompt, qid=qid, vs=vs, vinfo=vinfo, flags=d[p + 12], opts=[], default=None,
                       conds=[(sc[0], list(sc[1])) for sc in scope if sc[0] in COND_KIND])
            if code in (0x05, 0x07):    # ONE_OF / NUMERIC：+13 低两位是数据宽度
                cur["size"] = 1 << (d[p + 13] & 3)
            questions.append(cur)
        elif code in EXPR_OPS and scope and scope[-1][2]:
            if code == 0x12:            # EQ_ID_VAL：QuestionId u16 + 值 u16
                qid, val = struct.unpack_from("<HH", d, p + 2)
                scope[-1][1].append((code, (qid, [val])))
            else:
                scope[-1][1].append((code, None))
        elif code == 0x09 and cur is not None:       # ONE_OF_OPTION：文字 u16、Flags u8、类型 u8、值
            text, oflags, vtype = struct.unpack_from("<HBB", d, p + 2)
            val = int.from_bytes(d[p + 6:p + 6 + TYPESIZE.get(vtype, 1)], "little")
            cur["opts"].append(dict(text=text, val=val, default=bool(oflags & 0x10), mfg=bool(oflags & 0x20)))
        elif code == 0x5B and cur is not None:       # DEFAULT：DefaultId u16、类型 u8、值
            did, vtype = struct.unpack_from("<HB", d, p + 2)
            if did == 0:
                cur["default"] = int.from_bytes(d[p + 5:p + 5 + TYPESIZE.get(vtype, 1)], "little")
        if scoped:                     # 条件作用域之后紧跟表达式，先开始收
            if code in EXPR_OPS and scope and scope[-1][2]:
                scope.append([0, scope[-1][1], True])       # 带作用域的表达式（EQ_ID_VAL 0x86 这种）：里面的 NOT/OR 等还属于同一个表达式
            else:
                scope.append([code if code in COND_KIND else 0, [], code in COND_KIND])
        p += length
    return varstores, questions


def c_str(t):
    """C 字符串字面量：源文件是 UTF-8，非 ASCII 字符直接写（编译器按 UTF-8 处理），只转义引号和反斜杠。"""
    return '"' + t.replace("\\", "\\\\").replace('"', '\\"') + '"'


def esc(s):
    """C 注释里不能出现 */。"""
    return s.replace("*/", "* /")


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PE
    d = open(path, "rb").read()
    ifr = load_ifr_dump()
    S, F = ifr.scan_packages(d)
    strs = {o: ifr.parse_strings(d, o, ln)[2] for o, ln, lang in S}
    langs = {o: lang for o, ln, lang in S}
    # 找主画面表单集：表单包第一个操作码是 FORM_SET，+2 起 16 字节是 GUID
    main, nexts = None, []
    for i, (fo, fl) in enumerate(F):
        if d[fo + 4] == 0x0E and guid_str(d[fo + 6:fo + 22]) == MAIN_FORMSET:
            main = (fo, fl)
            nxt = F[i + 1][0] if i + 1 < len(F) else len(d)
            nexts = [o for o, ln, lang in S if fo < o < nxt]        # 属于这个表单集的字符串包：在它后面、下一个表单包前面
            break
    zh = [o for o in nexts if langs[o].lower().startswith("zh")]
    en = [o for o in nexts if langs[o].lower().startswith("en")]
    print("主画面表单包 @0x%x 长 0x%x，字符串包：%s" % (main[0], main[1], [(langs[o], hex(o)) for o in nexts]))
    if not main:
        raise SystemExit("没找到主画面表单集 %s" % MAIN_FORMSET)
    S_zh = strs[zh[0]] if zh else {}
    S_en = strs[en[0]] if en else {}
    varstores, questions = walk_form(d, main[0], main[1])
    titles = {q["qid"]: clean(S_zh.get(q["prompt"], "")) for q in questions}

    oem_id = [vid for vid, (name, guid, size, attrs) in varstores.items() if name == "OemConfig" and guid == OEMCONFIG_GUID]
    if len(oem_id) != 1:
        raise SystemExit("OemConfig 存储：%r" % list(varstores.values()))
    oem_id, oem_size, oem_attrs = oem_id[0], varstores[oem_id[0]][2], varstores[oem_id[0]][3]
    print("varstores:", {vid: v[:3] + (hex(v[3]),) for vid, v in varstores.items()})

    qoff = {q["qid"]: q["vinfo"] for q in questions if q["vs"] == oem_id}      # 题目号 → OemConfig 偏移（隐藏的标志字节）
    rows, skipped, problems = [], [], []
    for q in questions:
        if q["op"] != 0x05 or q["vs"] != oem_id or q.get("size") != 1:
            continue                                   # 只收 OemConfig 里的单字节单选项
        off = q["vinfo"]
        label = clean(S_zh.get(q["prompt"], ""))
        if off in SKIP:                   # 有标题但原界面恒隐藏：内部状态，不进表
            skipped.append((q["qid"], off, [o["val"] for o in q["opts"]], SKIP[off]))
            continue
        if not off in ANN:
            if label:
                problems.append("表单里有、ANN 里没有的设置项：qid %d OemConfig+0x%x %r" % (q["qid"], off, label))
            else:
                skipped.append((q["qid"], off, q["opts"] and [o["val"] for o in q["opts"]]))
            continue
        a = ANN[off]
        notes = []
        hidden = readonly = False
        for kind, expr in q["conds"]:
            c = const_of(expr)
            if kind == 0x0A and c is True:
                hidden = True
            elif kind == 0x19 and c is True:
                readonly = True
            elif c is not False:
                notes.append("%s_IF %s" % (COND_KIND[kind], expr_str(expr, titles)))
        if a.get("readonly"):
            readonly = True
        if readonly and not a.get("readonly"):
            problems.append("qid %d +0x%x 在原界面恒为只读，但 ANN 没标 readonly" % (q["qid"], off))
        # "按标志隐藏"的条件：原界面在 oem[cap_off] == cap_val（cap_neg 时是不等于）时隐藏这一项，说明这种状态下它不适用
        cap = None
        for kind, expr in q["conds"]:
            if kind != 0x0A or const_of(expr) is not None:
                continue
            if len(expr) == 1 and expr[0][0] == 0x12 and expr[0][1][0] in qoff:
                cap = (qoff[expr[0][1][0]], expr[0][1][1][0], 0)
            elif len(expr) == 2 and expr[0][0] == 0x12 and expr[1][0] == 0x17 and expr[0][1][0] in qoff:
                cap = (qoff[expr[0][1][0]], expr[0][1][1][0], 1)
        dflt = next((o["val"] for o in q["opts"] if o["default"]), None)
        if dflt is None:
            dflt = next((o["val"] for o in q["opts"] if o["mfg"]), -1)        # 没有标准默认就取出厂默认；都没有记 -1
        rows.append(dict(qid=q["qid"], off=off, label=label or "(无标题)", en=clean(S_en.get(q["prompt"], "")), a=a, opts=q["opts"],
                         reset=bool(q["flags"] & QF_RESET_REQUIRED), cb=bool(q["flags"] & QF_CALLBACK), hidden=hidden,
                         readonly=bool(readonly), notes=notes, form_off=q["off"], cap=cap, defval=dflt))
    have = {r["off"] for r in rows}
    for off in ANN:
        if off not in have and not (off in [q["vinfo"] for q in questions if q["vs"] == oem_id]):
            problems.append("ANN 里有、表单里没有的偏移：0x%x" % off)
    if problems:
        raise SystemExit("设置表和手写标注对不上：\n  " + "\n  ".join(problems))

    # 选项池：每项的选项按顺序连着放（不去重，保证 opt0 + n_opts 就是这一项的全部选项）
    pool = []
    for r in rows:
        r["opt0"] = len(pool)
        for o in r["opts"]:
            pool.append((clean(S_zh.get(o["text"], "")) or "?", o["val"]))
        if len(r["opts"]) > 4:
            raise SystemExit("qid %d 的选项超过 4 个" % r["qid"])

    rows.sort(key=lambda r: (CATS.index(r["a"]["cat"]), r["form_off"]))
    out = []
    w = out.append
    w("/* 由 gui/gen_settings.py 从固件 Setup 模块的真实表单生成，不要手改：改 gui/gen_settings.py 里的 ANN 后重新 build。")
    w(" * 源：%s" % esc(os.path.relpath(path, ROOT)))
    w(" * 表单集 %s（主画面），表单包 @0x%x；OemConfig = %s，0x%x 字节。" % (MAIN_FORMSET, main[0], OEMCONFIG_GUID, oem_size))
    w(" * 手写标注（分类、说明、风险提示）在 gen_settings.py 的 ANN 里；偏移、选项、默认值、标志、显示条件来自表单。 */")
    w('#include "settings.h"')
    w("")
    w("const sopt_t setting_opts[] = {")
    for text, val in pool:
        w("    {%s, 0x%02x}," % (c_str(text or "?"), val))
    w("};")
    w("")
    w("/* 分类：下标和 settings.h 的 SCAT_* 对应 */")
    w("const char *const setting_cat_names[SETTING_CAT_N] = {%s};" % ", ".join(c_str(CAT_NAMES_ZH[c]) for c in CATS))
    w("")
    w("/* 设置项：按分类排序。opt0/n_opts 指向 setting_opts 里连着的几个选项。flags 见 settings.h 的 SF_*。 */")
    w("")
    w("const int settings_n = %d;" % len(rows))
    w("const setting_t settings[] = {")
    for r in rows:
        a = r["a"]
        ff = []
        if r["reset"]:
            ff.append("SF_RESET")
        if r["hidden"]:
            ff.append("SF_HIDDEN")
        if r["cb"]:
            ff.append("SF_CALLBACK")
        if r["readonly"]:
            ff.append("SF_READONLY")
        for v in sorted(a.get("risk", {})):
            if v > 7:
                raise SystemExit("qid %d 的风险取值 %d 超过 SF_RISK 能表示的范围（0..7）" % (r["qid"], v))
            ff.append("SF_RISK(%d)" % v)
        flags = " | ".join(ff) or "0"
        cap = r["cap"] or (0, 0, 0)
        w("    {%d, 0x%03x, SCAT_%s, %d, %d, %d, %s, 0x%03x, %d, %d, %s, %s}," % (
            r["qid"], r["off"], a["cat"].upper(), len(r["opts"]), r["opt0"], r["defval"], flags,
            cap[0], cap[1], cap[2],
            c_str(r["label"]),
            c_str(a["desc"]) if a["desc"] else "NULL"))
    w("};")
    w("")
    w("/* 风险确认框文字 */")
    w("const setting_risk_t setting_risks[] = {")
    n = 0
    for r in rows:
        for v, text in sorted(r["a"].get("risk", {}).items()):
            w("    {%d, 0x%02x, %s}," % (r["qid"], v, c_str(text)))
            n += 1
    w("};")
    risk_by_row = []
    for r in rows:
        items = [(v, t) for v, t in sorted(r["a"].get("risk", {}).items())]
        risk_by_row.append((r["qid"], items))
    w("")
    w("/* 每个设置项的风险条目在 setting_risks 里的 [起, 止) */")
    w("const setting_rng_t setting_risk_rng[] = {")
    pos = 0
    for qid, items in risk_by_row:
        w("    {%d, %d}," % (pos, pos + len(items)))
        pos += len(items)
    w("};")
    w("const int setting_risks_n = %d;" % n)
    w("")
    w("/* 生成时的核对信息（只读）：选项默认值、原界面的显示条件、被跳过的内部状态字节 */")
    for r in rows:
        opts = "，".join("%s=%d%s%s" % (clean(S_zh.get(o["text"], "")) or "?", o["val"], "(默认)" if o["default"] else "",
                                        "(出厂)" if o["mfg"] else "") for o in r["opts"])
        w("/* qid %-5d +0x%03x %-22s 英文:%-28s 选项：%s；默认=%d%s%s */" % (
            r["qid"], r["off"], r["label"], r["en"], esc(opts), r["defval"],
            ("；原界面：" + esc("；".join(r["notes"]))) if r["notes"] else "",
            "；原界面恒隐藏" if r["hidden"] else ""))
    for item in skipped:
        qid, off, vals = item[:3]
        why = item[3] if len(item) > 3 else "无标题"
        w("/* 内部状态字节（%s，不进表）：qid %d +0x%x 取值 %s */" % (esc(why), qid, off, vals))

    os.makedirs(os.path.join(HERE, "build"), exist_ok=True)
    with open(os.path.join(HERE, "build", "settings_data.c"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")

    ref = os.path.join(HERE, "data", "oemconfig_live.bin")
    blob = open(ref, "rb").read()
    if len(blob) != oem_size:
        raise SystemExit("data/oemconfig_live.bin 长度 0x%x 和表单里 OemConfig 的大小 0x%x 不一致" % (len(blob), oem_size))
    with open(os.path.join(HERE, "build", "oemconfig_ref.c"), "w", encoding="utf-8") as f:
        f.write("/* 由 gui/gen_settings.py 从 data/oemconfig_live.bin（2026-12-03 真机 NVRAM 读数里提取的 OemConfig）生成，不要手改。\n"
                " * 只在模拟环境里（没有真实变量）当参考数据；真机上不使用。 */\n"
                "#include \"settings.h\"\nconst unsigned char oemconfig_ref[0x%x] = {\n" % len(blob))
        for i in range(0, len(blob), 16):
            f.write("    " + ", ".join("0x%02x" % b for b in blob[i:i + 16]) + ",\n")
        f.write("};\n")

    print("设置表：%d 项（%s），选项 %d 个，风险确认 %d 条；跳过内部状态字节 %d 个" % (
        len(rows), "、".join("%s %d" % (CAT_NAMES_ZH[c], sum(1 for r in rows if r["a"]["cat"] == c)) for c in CATS if any(r["a"]["cat"] == c for r in rows)),
        len(pool), n, len(skipped)))
    for r in rows:
        print("  qid %-5d +0x%03x %-6s %-16s %s%s%s%s" % (
            r["qid"], r["off"], CAT_NAMES_ZH[r["a"]["cat"]], r["label"],
            "/".join("%s=%d" % (clean(S_zh.get(o["text"], "")) or "?", o["val"]) for o in r["opts"]),
            " 需重启" if r["reset"] else "", " 回调" if r["cb"] else "", " 恒隐藏" if r["hidden"] else ""))


if __name__ == "__main__":
    main()
