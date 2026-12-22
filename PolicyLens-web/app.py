from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi import Body
import json
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List, Optional
import difflib, re, io, os, tempfile
from pathlib import Path

BASE = Path(__file__).parent
app = FastAPI(title="PolicyLens", version="1.0.0")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

@app.get("/")
def home():
    return FileResponse(BASE / "static" / "index.html")

def extract_text(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".txt":
        return data.decode("utf-8-sig", errors="replace")
    if ext == ".pdf":
        try:
            import fitz
            doc = fitz.open(stream=data, filetype="pdf")
            extracted = "\n".join(page.get_text() for page in doc)
            if len(extracted.strip()) < 40:
                try:
                    import pytesseract
                    from PIL import Image
                    pages = []
                    for page in doc:
                        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                        image = Image.open(io.BytesIO(pix.tobytes("png")))
                        pages.append(pytesseract.image_to_string(image))
                    ocr_text = "\n".join(pages)
                    if len(ocr_text.strip()) > len(extracted.strip()): extracted = ocr_text
                except Exception:
                    pass
            return extracted
        except ImportError:
            raise HTTPException(400, "PDF support needs PyMuPDF. Run install.bat / install.sh first.")
        except Exception as e:
            raise HTTPException(400, f"Could not read PDF: {e}")
    if ext == ".docx":
        try:
            from docx import Document
            doc = Document(io.BytesIO(data))
            return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except ImportError:
            raise HTTPException(400, "DOCX support needs python-docx. Run install.bat / install.sh first.")
        except Exception as e:
            raise HTTPException(400, f"Could not read DOCX: {e}")
    raise HTTPException(400, "Unsupported file type. Upload PDF, DOCX, or TXT.")

def split_clauses(text):
    text = text.replace("\r", "")
    # Prefer numbered/labelled clause boundaries; fall back to paragraph-sized blocks.
    lines = [x.strip() for x in text.split("\n") if x.strip()]
    clauses, current, label = [], [], None
    pat = re.compile(r"^((?:\d+(?:\.\d+)*|[A-Z](?:\.\d+)?|Article\s+\w+|Section\s+\w+)[.)]?)\s+(.+)$", re.I)
    for line in lines:
        m = pat.match(line)
        if m and (current or len(line) > 20):
            if current:
                clauses.append({"ref": label or f"Clause {len(clauses)+1}", "text": " ".join(current)})
            label, current = m.group(1), [m.group(2)]
        else:
            current.append(line)
    if current:
        clauses.append({"ref": label or f"Clause {len(clauses)+1}", "text": " ".join(current)})
    if len(clauses) < 2:
        chunks = [p.strip() for p in re.split(r"\n\s*\n|(?<=[.!?])\s+(?=[A-Z])", text) if p.strip()]
        clauses = [{"ref": f"Clause {i+1}", "text": p} for i,p in enumerate(chunks)]
    return clauses or [{"ref":"Full document","text":text.strip()}]

def category(text):
    t=text.lower()
    rules = [
        ("Eligibility", ["eligible","eligibility","qualif","criteria","age limit","income limit"]),
        ("Financial", ["fee","fund","scholarship","income","payment","amount","financial","grant","penalty"]),
        ("Timeline", ["deadline","within","days","date","period","month","year","due"]),
        ("Rights and Access", ["right","access","appeal","disability","accommodation","withdraw","consent"]),
        ("Legal and Compliance", ["shall","must comply","regulation","law","legal","mandatory","violation"]),
        ("Administrative", ["certificate","document","submit","application","form","office","committee"]),
        ("Operational", ["attendance","procedure","process","class","work","hours"]),
        ("Scope", ["all students","department","institution","covered","applies to","scope"])
    ]
    for c, words in rules:
        if any(w in t for w in words): return c
    return "Operational"

def severity(text, change):
    t=text.lower()
    high_terms=["must","mandatory","ineligible","disqualif","terminate","prohibit","penalty","suspend","revoke","increase by","reduced to"]
    medium_terms=["deadline","income","attendance","appeal","certificate","fee","eligib","require"]
    if any(w in t for w in ["terminate","revok","permanently disqualif","expulsion","prohibit all"]): return "Critical"
    if any(w in t for w in high_terms): return "High"
    if any(w in t for w in medium_terms): return "Medium"
    if change in ("Added","Deleted","Semantically modified"): return "Low"
    return "Informational"

def impact_for(text, change, cat):
    t=text.lower()
    if cat=="Eligibility": who="Applicants and currently enrolled beneficiaries"
    elif cat=="Financial": who="Applicants, beneficiaries, and finance administrators"
    elif cat=="Timeline": who="Applicants and policy administrators"
    elif cat=="Rights and Access": who="People seeking access, accommodations, or review"
    elif cat=="Administrative": who="Applicants and administrative staff"
    elif cat=="Legal and Compliance": who="The organization and people subject to the policy"
    else: who="People covered by the policy and implementing teams"
    if change=="Added":
        expl="A new provision appears in the revised document. Its practical effect depends on how the requirement is implemented."
    elif change=="Deleted":
        expl="A provision present in the earlier document is absent from the revised document. Confirm whether the underlying process or protection has moved elsewhere."
    elif change=="Modified":
        expl="The wording has changed. Review the exact additions and removals to determine whether the requirement, threshold, or process has materially shifted."
    elif change=="Semantically modified":
        expl="The wording is substantially different while retaining some textual similarity. Human review is needed to confirm whether the meaning has changed."
    else:
        expl="The provision appears materially consistent across the compared versions."
    if any(x in t for x in ["increase","reduced","higher","lower","within 7","within seven"]):
        expl += " The revised threshold or time period may change the effort or eligibility needed to comply."
    return expl, who

def compare(a, b):
    old=a["clauses"]; new=b["clauses"]
    used=set(); changes=[]
    # Match by exact reference first, then best text similarity.
    for oi, oc in enumerate(old):
        best=None; bestscore=0
        for ni,nc in enumerate(new):
            if ni in used: continue
            refmatch = oc["ref"].lower()==nc["ref"].lower()
            score=difflib.SequenceMatcher(None, re.sub(r'\W+',' ',oc["text"].lower()), re.sub(r'\W+',' ',nc["text"].lower())).ratio()
            adjusted=score + (0.35 if refmatch else 0)
            if adjusted>bestscore: bestscore,best=adjusted,ni
        if best is not None and bestscore >= 0.48:
            used.add(best); nc=new[best]
            sim=difflib.SequenceMatcher(None,oc["text"],nc["text"]).ratio()
            if sim >= .985:
                typ="Unchanged"
            elif sim >= .60:
                typ="Modified"
            else:
                typ="Semantically modified"
            if oc["ref"] != nc["ref"] and typ=="Unchanged": typ="Renumbered"
            changes.append(make_change(oc,nc,typ,sim))
        elif best is not None and bestscore >= 0.32:
            used.add(best); nc=new[best]
            uncertain=make_change(oc,nc,"Uncertain match",difflib.SequenceMatcher(None,oc["text"],nc["text"]).ratio())
            uncertain["explanation"]="This provision may correspond to a clause in the revised document, but the match is not reliable enough to confirm. Compare the source wording manually."
            uncertain["confidence"]=min(49,uncertain["confidence"])
            changes.append(uncertain)
        else:
            changes.append(make_change(oc,None,"Deleted",0.0))
    for ni,nc in enumerate(new):
        if ni not in used: changes.append(make_change(None,nc,"Added",0.0))
    return changes

def make_change(old,new,typ,sim):
    body=(old or {}).get("text","") + " " + (new or {}).get("text","")
    cat=category(body); sev=severity(body,typ); explanation,stake=impact_for(body,typ,cat)
    confidence=round((sim if typ not in ("Added","Deleted") else .9)*100)
    return {
        "id":f"chg-{abs(hash(((old or {}).get('ref'),(new or {}).get('ref'),body)))%10000000}",
        "old_ref":(old or {}).get("ref","—"),"new_ref":(new or {}).get("ref","—"),
        "old_text":(old or {}).get("text",""),"new_text":(new or {}).get("text",""),
        "type":typ,"category":cat,"severity":sev,"confidence":confidence,
        "explanation":explanation,"stakeholders":stake,
        "evidence":"Evidence: the clause text shown in the original and revised panels.",
        "review_note":""
    }

def analyze_docs(docs, mode="sequential"):
    comparisons=[]
    pairs=[]
    if len(docs)==2: pairs=[(0,1)]
    elif mode=="baseline": pairs=[(0,1),(0,2)]
    else: pairs=[(0,1),(1,2)]
    for x,y in pairs:
        changes=compare(docs[x],docs[y])
        comparisons.append({"label":f"{docs[x]['name']} → {docs[y]['name']}","from":docs[x]["name"],"to":docs[y]["name"],"changes":changes})
    flat=[c for p in comparisons for c in p["changes"]]
    counts={k:sum(1 for c in flat if c["type"]==k) for k in ["Added","Deleted","Modified","Semantically modified","Renumbered","Unchanged","Uncertain match"]}
    severity_counts={k:sum(1 for c in flat if c["severity"]==k) for k in ["Critical","High","Medium","Low","Informational"]}
    cat_counts={}
    for c in flat: cat_counts[c["category"]]=cat_counts.get(c["category"],0)+1
    significant=sorted([c for c in flat if c["type"]!="Unchanged"],key=lambda c:({"Critical":0,"High":1,"Medium":2,"Low":3,"Informational":4}.get(c["severity"],5)))[:8]
    summary=f"Compared {len(docs)} policy document(s) across {len(comparisons)} comparison(s). The analysis identified {len(flat)} clause-level results, including {counts['Added']} additions, {counts['Deleted']} deletions and {counts['Modified']+counts['Semantically modified']} modified provisions. Review the higher-severity items first; all impact assessments are potential implications inferred from document text."
    return {"documents":[{"name":d["name"],"clauses":len(d["clauses"])} for d in docs],"comparisons":comparisons,"counts":counts,"severity_counts":severity_counts,"category_counts":cat_counts,"total":len(flat),"summary":summary,"significant":significant,"method":mode}

@app.post("/api/analyze")
async def analyze(files: List[UploadFile] = File(...), mode: str="sequential"):
    if len(files) not in (2,3): raise HTTPException(400,"Upload two or three documents.")
    docs=[]
    for f in files:
        data=await f.read()
        if len(data)>20*1024*1024: raise HTTPException(400,f"{f.filename} exceeds the 20 MB limit.")
        txt=extract_text(f.filename or "policy.txt",data)
        if not txt.strip(): raise HTTPException(400,f"No readable text found in {f.filename}. Scanned PDFs may need OCR before upload.")
        docs.append({"name":f.filename,"clauses":split_clauses(txt)})
    return analyze_docs(docs,mode)

@app.get("/api/sample")
def sample():
    samples=[
    {"name":"Scholarship Policy — 2024","clauses":split_clauses("""1. Eligibility: Applicants must have a household annual income below ₹5,00,000 and maintain a minimum CGPA of 7.0.
2. Attendance: Students must maintain at least 75% attendance in each semester.
3. Income Certificate: Applicants must submit an income certificate issued within the previous twelve months.
4. Application Deadline: Applications must be submitted by 30 September each academic year.
5. Appeals: Applicants may appeal a rejection within 15 working days of notification.
6. Disbursement: Scholarship funds are released in two equal instalments each academic year.
7. Renewal: Recipients must submit a renewal application at the end of each academic year.
8. Paper applications: Applicants may submit a signed paper application to the scholarship office.""")},
    {"name":"Scholarship Policy — 2025","clauses":split_clauses("""1. Eligibility: Applicants must have a household annual income below ₹4,00,000 and maintain a minimum CGPA of 7.5.
2. Attendance: Students must maintain at least 80% attendance in each semester.
3. Income Certificate: Applicants must submit an income certificate issued within the previous six months.
4. Application Deadline: Applications must be submitted by 15 September each academic year.
5. Appeals: Applicants may appeal a rejection within 10 working days of notification.
6. Disbursement: Scholarship funds are released in two equal instalments each academic year.
7. Renewal: Recipients must submit a renewal application at the end of each academic year.
8. Verification: The institution may verify submitted documents with the issuing authority before approving an application.""")},
    {"name":"Scholarship Policy — 2026","clauses":split_clauses("""1. Eligibility: Applicants must have a household annual income below ₹4,00,000 and maintain a minimum CGPA of 7.5. Students with documented disabilities may request a reasonable academic accommodation during assessment.
2. Attendance: Students must maintain at least 80% attendance in each semester, except where an approved accommodation applies.
3. Income Certificate: Applicants must submit an income certificate issued within the previous six months.
4. Application Deadline: Applications must be submitted by 10 September each academic year.
5. Appeals: Applicants may appeal a rejection within 7 working days of notification.
6. Disbursement: Scholarship funds are released in three instalments linked to semester registration.
7. Renewal: Recipients must submit a renewal application before the start of the next academic year.
10. Verification: The institution may verify submitted documents with the issuing authority before approving an application.
9. Review Committee: A review committee shall publish written reasons for decisions on appeals.""")}
    ]
    return analyze_docs(samples,"sequential")


@app.post("/api/export/xlsx")
def export_xlsx(payload: dict = Body(...)):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise HTTPException(501, "Excel export requires openpyxl. Install the requirements again.")
    wb = Workbook()
    ws = wb.active; ws.title = "Change register"
    rows = payload.get("rows", [])
    headers = list(rows[0].keys()) if rows else ["No results"]
    ws.append(headers)
    for row in rows: ws.append([row.get(h, "") for h in headers])
    for cell in ws[1]:
        cell.font = Font(name="Aptos", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="344F3D")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.freeze_panes = "A2"; ws.auto_filter.ref = ws.dimensions
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        width = min(52, max(14, max(len(str(c.value or "")) for c in col[:30]) + 2))
        ws.column_dimensions[letter].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row: cell.alignment = Alignment(wrap_text=True, vertical="top")
    summary = wb.create_sheet("Review notes")
    summary.append(["Executive summary", payload.get("summary", "")])
    summary.append(["Human review notes", payload.get("notes", "")])
    summary.column_dimensions["A"].width = 24; summary.column_dimensions["B"].width = 100
    for row in summary.iter_rows():
        for cell in row: cell.alignment = Alignment(wrap_text=True, vertical="top")
    output = io.BytesIO(); wb.save(output); output.seek(0)
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition":"attachment; filename=policylens-report.xlsx"})

@app.get("/api/health")
def health(): return {"status":"ok","app":"PolicyLens"}
