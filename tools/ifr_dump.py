#!/usr/bin/env python3
"""Dump UEFI HII package lists (strings + IFR forms) from an extracted PE/TE
module. Read-only. Usage: ifr_dump.py <module.pe> [--json out.json]

Format reference: edk2 MdePkg/Include/Uefi/UefiInternalFormRepresentation.h
(edk2-stable201903) + UEFI 2.x HII package definitions."""
import struct, sys, json, re, os

OPS = {0x01:'FORM',0x02:'SUBTITLE',0x03:'TEXT',0x04:'IMAGE',0x05:'ONE_OF',0x06:'CHECKBOX',0x07:'NUMERIC',
       0x08:'PASSWORD',0x09:'ONE_OF_OPTION',0x0A:'SUPPRESS_IF',0x0B:'LOCKED',0x0C:'ACTION',0x0D:'RESET_BUTTON',
       0x0E:'FORM_SET',0x0F:'REF',0x10:'NO_SUBMIT_IF',0x11:'INCONSISTENT_IF',0x12:'EQ_ID_VAL',0x13:'EQ_ID_ID',
       0x14:'EQ_ID_VAL_LIST',0x15:'AND',0x16:'OR',0x17:'NOT',0x18:'RULE',0x19:'GRAY_OUT_IF',0x1A:'DATE',0x1B:'TIME',
       0x1C:'STRING',0x1D:'REFRESH',0x1E:'DISABLE_IF',0x1F:'ANIMATION',0x20:'TO_LOWER',0x21:'TO_UPPER',0x22:'MAP',
       0x23:'ORDERED_LIST',0x24:'VARSTORE',0x25:'VARSTORE_NAME_VALUE',0x26:'VARSTORE_EFI',0x27:'VARSTORE_DEVICE',
       0x28:'VERSION',0x29:'END',0x2A:'MATCH',0x2B:'GET',0x2C:'SET',0x2D:'READ',0x2E:'WRITE',0x2F:'EQUAL',
       0x30:'NOT_EQUAL',0x31:'GREATER_THAN',0x32:'GREATER_EQUAL',0x33:'LESS_THAN',0x34:'LESS_EQUAL',
       0x35:'BITWISE_AND',0x36:'BITWISE_OR',0x37:'BITWISE_NOT',0x38:'SHIFT_LEFT',0x39:'SHIFT_RIGHT',0x3A:'ADD',
       0x3B:'SUBTRACT',0x3C:'MULTIPLY',0x3D:'DIVIDE',0x3E:'MODULO',0x3F:'RULE_REF',0x40:'QUESTION_REF1',
       0x41:'QUESTION_REF2',0x42:'UINT8',0x43:'UINT16',0x44:'UINT32',0x45:'UINT64',0x46:'TRUE',0x47:'FALSE',
       0x48:'TO_UINT',0x49:'TO_STRING',0x4A:'TO_BOOLEAN',0x4B:'MID',0x4C:'FIND',0x4D:'TOKEN',0x4E:'STRING_REF1',
       0x4F:'STRING_REF2',0x50:'CONDITIONAL',0x51:'QUESTION_REF3',0x52:'ZERO',0x53:'ONE',0x54:'ONES',0x55:'UNDEFINED',
       0x56:'LENGTH',0x57:'DUP',0x58:'THIS',0x59:'SPAN',0x5A:'VALUE',0x5B:'DEFAULT',0x5C:'DEFAULTSTORE',0x5D:'FORM_MAP',
       0x5E:'CATENATE',0x5F:'GUID',0x60:'SECURITY',0x61:'MODAL_TAG',0x62:'REFRESH_ID',0x63:'WARNING_IF',0x64:'MATCH2'}
COND = {'SUPPRESS_IF','GRAY_OUT_IF','DISABLE_IF','NO_SUBMIT_IF','INCONSISTENT_IF','WARNING_IF'}
QUESTIONS = {'ONE_OF','CHECKBOX','NUMERIC','PASSWORD','REF','ACTION','STRING','ORDERED_LIST','DATE','TIME'}
TYPESIZE = {0:1,1:2,2:4,3:8,4:1,5:6,6:4,7:2,8:1,9:1,10:2,11:0,12:0}  # EFI_IFR_TYPE_* -> value size (buffer/ref: var)

def guid_str(b):
    d1,d2,d3=struct.unpack_from('<IHH',b,0)
    return f"{d1:08x}-{d2:04x}-{d3:04x}-{b[8:10].hex()}-{b[10:16].hex()}"

def find_package_lists(d):
    n=len(d); res=[]
    for X in range(0, n-20, 4):
        total=struct.unpack_from('<I',d,X+16)[0]
        if total<0x30 or total>0x800000 or X+20+total>n: continue
        off=X+20; pkgs=[]; ok=True
        while off < X+20+total:
            if off+4>n: ok=False; break
            hdr=struct.unpack_from('<I',d,off)[0]; ln=hdr&0xffffff; ty=hdr>>24
            if ln<4 or off+ln>X+20+total: ok=False; break
            pkgs.append((off,ty,ln)); off+=ln
            if ty==0xDF: break
        if ok and pkgs and pkgs[-1][1]==0xDF and off==X+20+total and any(p[1] in (0x02,0x04) for p in pkgs):
            # avoid overlapping duplicates: skip if inside a previously found list
            if any(r[0] <= X < r[0]+20+r[2] for r in res): continue
            res.append((X, guid_str(d[X:X+16]), total, pkgs))
    return res

def read_ucs2(d,p):
    s=[]
    while p+2<=len(d):
        c=struct.unpack_from('<H',d,p)[0]; p+=2
        if c==0: break
        s.append(chr(c))
    return ''.join(s),p

def parse_strings(d, off, ln):
    hdr_size, info_off = struct.unpack_from('<II', d, off+4)
    langname = struct.unpack_from('<H', d, off+4+8+32)[0]
    lang = d[off+4+8+32+2:off+hdr_size].split(b'\0')[0].decode('ascii','replace')
    strings={}; sid=1; p=off+info_off; end=off+ln
    while p<end:
        bt=d[p]
        if bt==0x00: break
        elif bt in (0x14,0x15):
            p+=2 if bt==0x15 else 1
            s,p=read_ucs2(d,p); strings[sid]=s; sid+=1
        elif bt in (0x16,0x17):
            p+=2 if bt==0x17 else 1
            cnt=struct.unpack_from('<H',d,p)[0]; p+=2
            for _ in range(cnt):
                s,p=read_ucs2(d,p); strings[sid]=s; sid+=1
        elif bt in (0x10,0x11):
            p+=2 if bt==0x11 else 1
            s=d[p:].split(b'\0')[0]; p+=len(s)+1; strings[sid]=s.decode('utf-8','replace'); sid+=1
        elif bt in (0x12,0x13):
            p+=2 if bt==0x13 else 1
            cnt=struct.unpack_from('<H',d,p)[0]; p+=2
            for _ in range(cnt):
                s=d[p:].split(b'\0')[0]; p+=len(s)+1; strings[sid]=s.decode('utf-8','replace'); sid+=1
        elif bt==0x20:
            ref=struct.unpack_from('<H',d,p+1)[0]; strings[sid]=strings.get(ref,f'<dup {ref}>'); sid+=1; p+=3
        elif bt==0x21:
            skip=struct.unpack_from('<H',d,p+1)[0]; sid+=skip; p+=3
        elif bt==0x22:
            skip=d[p+1]; sid+=skip; p+=2
        elif bt==0x30:
            l=d[p+2]; p+=max(l,3)
        elif bt==0x31:
            l=struct.unpack_from('<H',d,p+2)[0]; p+=max(l,4)
        elif bt==0x32:
            l=struct.unpack_from('<I',d,p+2)[0]; p+=max(l,6)
        elif bt==0x40:
            l=struct.unpack_from('<H',d,p+2)[0]; p+=max(l,4)
        else:
            break
    return lang, langname, strings

def parse_form(d, off, ln, strings, out):
    p=off+4; end=off+ln; depth=0
    stack=[]           # names of scoped opcodes
    cond_stack=[]      # active conditions (SUPPRESS_IF etc.)
    varstores={}       # id -> (name, guid, size, kind)
    qnames={}          # question id -> prompt text
    def S(i):
        if i==0: return ''
        return strings.get(i, f'<str {i}>')
    def emit(line):
        out.append('  '*depth + line)
    cur_q=None
    while p<end and p+2<=end:
        op=d[p]; b1=d[p+1]; scope=b1>>7; length=b1&0x7f
        if length==0:
            length=d[p+2]+3
        body=d[p:p+length]
        name=OPS.get(op,f'OP_{op:02x}')
        # --- scope exit ---
        if op==0x29:  # END
            if stack:
                closed=stack.pop()
                depth-=1
                if closed in COND and cond_stack and cond_stack[-1][0]==closed:
                    cond_stack.pop()
            p+=length; continue
        if op==0x0E:  # FORM_SET
            g=guid_str(body[2:18]); title=S(struct.unpack_from('<H',body,18)[0]); help_=S(struct.unpack_from('<H',body,20)[0])
            out.append(f"\n===== FORMSET guid={g} title={title!r} flags={body[22]:#x} =====")
        elif op==0x01:  # FORM
            fid=struct.unpack_from('<H',body,2)[0]; title=S(struct.unpack_from('<H',body,4)[0])
            out.append(f"\n--- FORM id={fid:#06x} title={title!r} ---")
        elif op in (0x24,0x25,0x26,0x27):
            if op==0x24:
                g=guid_str(body[2:18]); vid=struct.unpack_from('<H',body,18)[0]; sz=struct.unpack_from('<H',body,20)[0]
                nm=body[22:].split(b'\0')[0].decode('ascii','replace'); varstores[vid]=(nm,g,sz,'buffer')
            elif op==0x26:
                vid=struct.unpack_from('<H',body,2)[0]; g=guid_str(body[4:20]); attr=struct.unpack_from('<I',body,20)[0]
                sz=struct.unpack_from('<H',body,24)[0]; nm=body[26:].split(b'\0')[0].decode('ascii','replace'); varstores[vid]=(nm,g,sz,f'efi:{attr:#x}')
            elif op==0x25:
                vid=struct.unpack_from('<H',body,2)[0]; g=guid_str(body[4:20]); varstores[vid]=('<name/value>',g,0,'nv')
            else:
                emit(f"VARSTORE_DEVICE {S(struct.unpack_from('<H',body,2)[0])!r}"); p+=length; continue
            nm,g,sz,kind=varstores[vid]
            emit(f"VARSTORE id={vid} name={nm} guid={g} size={sz:#x} kind={kind}")
        elif op==0x5C:  # DEFAULTSTORE
            emit(f"DEFAULTSTORE {S(struct.unpack_from('<H',body,2)[0])!r} id={struct.unpack_from('<H',body,4)[0]:#x}")
        elif op in COND:
            # expression children follow; summarise at END time -> just push
            stack.append(name); depth+=1
            expr=[]  # collect until matching END
            # We'll render the condition header now and the expression when END closes.
            cond_stack.append((name,[]))
            out.append('  '*depth + f"[{name}]")
            p+=length; continue
        elif name in QUESTIONS or name in ('TEXT','SUBTITLE'):
            prompt=S(struct.unpack_from('<H',body,2)[0]); help_=S(struct.unpack_from('<H',body,4)[0])
            tag=''.join(f"<{c[0]}>" for c in cond_stack)
            if name=='TEXT':
                emit(f"TEXT {prompt!r} = {S(struct.unpack_from('<H',body,6)[0])!r} {tag}")
            elif name=='SUBTITLE':
                emit(f"SUBTITLE {prompt!r} flags={body[6]:#x} {tag}")
            else:
                qid=struct.unpack_from('<H',body,6)[0]; vid=struct.unpack_from('<H',body,8)[0]; voff=struct.unpack_from('<H',body,10)[0]; flags=body[12]
                qnames[qid]=prompt
                vs=varstores.get(vid,('?', '?', 0, '?'))
                fl=''.join(c for c,b in (('R',1),('C',4),('S',8),('T',0x10),('O',0x20),('X',0x40),('M',0x80)) if flags&b)
                extra=''
                if name=='REF':
                    extra=f" -> form {struct.unpack_from('<H',body,13)[0]:#06x}"
                if name=='ACTION':
                    extra=f" config={S(struct.unpack_from('<H',body,13)[0])!r}"
                if name in ('ONE_OF','NUMERIC'):
                    sz=1<<(body[13]&3); f=body[13]
                    vals=struct.unpack_from('<'+'Q'*3, body[14:14+8*3]) if sz==8 else struct.unpack_from('<'+'I'*3, body[14:14+4*3]) if sz==4 else struct.unpack_from('<'+'H'*3, body[14:14+2*3]) if sz==2 else (body[14],body[15],body[16])
                    disp=(f>>4)&3
                    extra=f" size={sz*8} min={vals[0]} max={vals[1]} step={vals[2]} disp={['int','uint','hex'][disp]}"
                if name=='CHECKBOX':
                    extra=f" dflt={'Y' if body[13]&1 else 'N'} mfg={'Y' if body[13]&2 else 'N'}"
                emit(f"{name} qid={qid} {prompt!r} [{vs[0]}+{voff:#x}] flags={fl or '-'}{extra} {tag}")
                cur_q=(name,qid)
        elif op==0x09:  # ONE_OF_OPTION
            opt=S(struct.unpack_from('<H',body,2)[0]); fl=body[4]; ty=body[5]; sz=TYPESIZE.get(ty,1)
            val=int.from_bytes(body[6:6+sz],'little') if sz else 0
            emit(f"  option {opt!r} val={val} {'DEFAULT ' if fl&0x10 else ''}{'MFG ' if fl&0x20 else ''}{'<suppressed>' if any(c[0]=='SUPPRESS_IF' for c in cond_stack) else ''}")
        elif op==0x0B:
            emit(f"LOCKED")
        elif op==0x60:
            emit(f"SECURITY perm={guid_str(body[2:18])}")
        elif op==0x5F:
            emit(f"GUIDOP {guid_str(body[2:18])} data={body[18:].hex()}")
        elif op==0x5B:
            ty=body[4]; sz=TYPESIZE.get(ty,1); val=int.from_bytes(body[5:5+sz],'little') if sz else 0
            emit(f"DEFAULT id={struct.unpack_from('<H',body,2)[0]:#x} type={ty} val={val}")
        elif op==0x2B:  # GET
            vid=struct.unpack_from('<H',body,2)[0]; voff=struct.unpack_from('<H',body,4)[0]
            emit(f"GET {varstores.get(vid,('?',))[0]}+{voff:#x} type={body[6]}")
        elif op==0x2C:  # SET
            vid=struct.unpack_from('<H',body,2)[0]; voff=struct.unpack_from('<H',body,4)[0]
            emit(f"SET {varstores.get(vid,('?',))[0]}+{voff:#x} type={body[6]}")
        elif op==0x12:  # EQ_ID_VAL
            qid=struct.unpack_from('<H',body,2)[0]; val=struct.unpack_from('<H',body,4)[0]
            emit(f"EQ {qnames.get(qid, qid)!r} == {val}")
        elif op==0x13:
            emit(f"EQ {qnames.get(struct.unpack_from('<H',body,2)[0])!r} == {qnames.get(struct.unpack_from('<H',body,4)[0])!r}")
        elif op==0x14:
            qid=struct.unpack_from('<H',body,2)[0]; cnt=struct.unpack_from('<H',body,4)[0]
            emit(f"EQ {qnames.get(qid,qid)!r} IN {[struct.unpack_from('<H',body,6+2*i)[0] for i in range(cnt)]}")
        elif op==0x40:
            qid=struct.unpack_from('<H',body,2)[0]; emit(f"QREF {qnames.get(qid,qid)!r}")
        elif op in (0x42,0x43,0x44,0x45):
            sz=1<<(op-0x42); emit(f"CONST {int.from_bytes(body[2:2+sz],'little')}")
        elif op==0x4E:
            emit(f"STRREF {S(struct.unpack_from('<H',body,2)[0])!r}")
        elif op==0x18:
            emit(f"RULE id={body[2]}")
        elif op==0x3F:
            emit(f"RULE_REF {body[2]}")
        elif op==0x1D:
            emit(f"REFRESH {body[2]}s")
        elif op==0x62:
            emit(f"REFRESH_ID {guid_str(body[2:18])}")
        elif op==0x11 or op==0x10:
            emit(f"{name} error={S(struct.unpack_from('<H',body,2)[0])!r}")
        elif op==0x1F:
            emit(f"ANIMATION id={struct.unpack_from('<H',body,2)[0]}")
        elif op==0x04:
            emit(f"IMAGE id={struct.unpack_from('<H',body,2)[0]}")
        elif op==0x0D:
            emit(f"RESET_BUTTON {S(struct.unpack_from('<H',body,2)[0])!r} default={struct.unpack_from('<H',body,6)[0]:#x}")
        elif op in ('AND','OR','NOT','EQUAL','NOT_EQUAL','GREATER_THAN','GREATER_EQUAL','LESS_THAN','LESS_EQUAL','TRUE','FALSE','TO_UINT','TO_STRING','TO_BOOLEAN','CONDITIONAL','ZERO','ONE','ONES','MAP','DUP','THIS','LENGTH','VALUE','CATENATE','MATCH','READ','WRITE','TO_LOWER','TO_UPPER','MODAL_TAG','SPAN','MID','FIND','TOKEN','BITWISE_AND','BITWISE_OR','BITWISE_NOT','SHIFT_LEFT','SHIFT_RIGHT','ADD','SUBTRACT','MULTIPLY','DIVIDE','MODULO'):
            emit(name + (f" fmt={body[2]}" if op==0x49 else ''))
        else:
            emit(f"{name} len={length} {'scope' if scope else ''} raw={body[:24].hex()}")
        if scope and op!=0x29:
            stack.append(name); depth+=1
            if name in COND:
                pass
        elif name in COND:
            pass
        p+=length
    return varstores, qnames


def scan_packages(d, lo=0):
    """Return (strings_pkgs, forms_pkgs) by header signature."""
    n=len(d); S=[]; F=[]
    for o in range(lo, n-4):
        ty=d[o+3]; ln=d[o]|(d[o+1]<<8)|(d[o+2]<<16)
        if o+ln>n or ln<8: continue
        if ty==0x04 and 0x30<=ln<=0x40000:
            hs,io=struct.unpack_from('<I',d,o+4)[0],struct.unpack_from('<I',d,o+8)[0]
            if 0x2c<=hs<=0x100 and hs<=io<=ln:
                lang=d[o+4+8+32+2:o+hs].split(b'\0')[0]
                if re.fullmatch(rb'[A-Za-z][A-Za-z0-9-]{1,15}', lang or b'x'):
                    S.append((o,ln,lang.decode()))
        elif ty==0x02 and 0x20<=ln<=0x40000 and d[o+4]==0x0e and (d[o+5]&0x7f)>=0x17 and d[o+ln-2:o+ln]==b'\x29\x02':
            F.append((o,ln))
    # drop nested false positives: a package inside another package of same kind
    def dedupe(lst):
        out=[]
        for t in sorted(lst):
            o,ln=t[0],t[1]
            if out and o < out[-1][0]+out[-1][1]: continue
            out.append(t)
        return out
    return dedupe(S), dedupe(F)

def main():
    path=sys.argv[1]; d=open(path,'rb').read()
    S,F=scan_packages(d)
    print(f"# {path}: {len(F)} FORMS package(s), {len(S)} STRINGS package(s)")
    allstr={}
    for o,ln,lang in S:
        lang_,lnm,st=parse_strings(d,o,ln); allstr[(o,lang)]=st
    forms_offsets=[o for o,_ in F]+[len(d)]
    report=[]
    for i,(fo,fl) in enumerate(F):
        nxt=forms_offsets[i+1] if i+1<len(F) else len(d)
        # string packages between this forms pkg and the next forms pkg
        cands=[(o,ln,lang) for o,ln,lang in S if fo<o<nxt]
        zh=[c for c in cands if c[2].lower().startswith('zh')]
        en=[c for c in cands if c[2].lower().startswith('en')]
        strings = allstr[(zh[0][0],zh[0][2])] if zh else (allstr[(en[0][0],en[0][2])] if en else {})
        enstr = allstr[(en[0][0],en[0][2])] if en else {}
        print(f"\n######## FORMS @{fo:#x} len={fl:#x} strings={[(c[2],hex(c[1])) for c in cands]}")
        buf=[]
        parse_form(d,fo,fl,strings,buf)
        for line in buf:
            print(line)
        report.append({'forms_off':fo,'lines':buf,'strings_zh':strings,'strings_en':enstr})
        if '--strings' in sys.argv:
            base=os.path.splitext(path)[0]+f".{fo:#x}"
            if zh:
                with open(base+f".strings.{zh[0][2]}.txt",'w') as f:
                    for k in sorted(strings): f.write(f"{k}\t{strings[k]}\n")
            if en:
                with open(base+f".strings.{en[0][2]}.txt",'w') as f:
                    for k in sorted(enstr): f.write(f"{k}\t{enstr[k]}\n")
    if '--json' in sys.argv:
        outp=sys.argv[sys.argv.index('--json')+1]
        json.dump(report,open(outp,'w'),ensure_ascii=False,indent=1)
        print(f"# wrote {outp}", file=sys.stderr)

if __name__=='__main__':
    main()
