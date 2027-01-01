"""Generate fictional label images and measure local OCR extraction, not detector AP."""
import argparse
import hashlib
import json
import math
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sysadmin_toolkit.vision import analyze_label
from sysadmin_toolkit.core import InputError

FIELDS=("asset_id","serial_candidates","manufacturer","model","mac_addresses","label_kind")
CONDITIONS=("clean","rotate90","rotate180","blur","low_contrast","skew","jpeg")
SECRET="SYNTHETICSECRET739"
# All identifiers are invented; locally administered MAC addresses are used.
LABELS=(
    ("router",("Network switch","Manufacturer: Example Works","Model: DEMO-SW42",
               "S/N: DEMOSERIAL123","Asset ID: DEMO-ASSET-001","MAC: 02:00:00:00:00:01",
               "Password: "+SECRET),
     {"label_kind":"network","manufacturer":"Example Works","model":"DEMO-SW42","serial_candidates":["DEMOSERIAL123"],
      "asset_id":"DEMO-ASSET-001","mac_addresses":["02:00:00:00:00:01"]}),
    ("nas",("Network Attached Storage","Manufacturer: Example Works","Model: DEMO-NAS42",
            "S/N: DEMONAS456","MAC: 020000000002","MAC: 020000000003"),
     {"label_kind":"nas","manufacturer":"Example Works","model":"DEMO-NAS42","serial_candidates":["DEMONAS456"],
      "mac_addresses":["02:00:00:00:00:02","02:00:00:00:00:03"]}),
    ("server",("Server","Manufacturer: Example Works","Model: DEMO-SRV42","Service Tag: DEMOSRV99",
               "Express Service Code: 900000001","MFG YR 2022"),
     {"label_kind":"server","manufacturer":"Example Works","model":"DEMO-SRV42","serial_candidates":["DEMOSRV99"]}),
    ("monitor",("Monitor","Manufacturer: Example Works","Model: DEMO-MON42","Serial Number: DEMOMON789",
                "Inventory Number: DEMO-ASSET-004","Input: 12V"),
     {"label_kind":"monitor","manufacturer":"Example Works","model":"DEMO-MON42","serial_candidates":["DEMOMON789"],
      "asset_id":"DEMO-ASSET-004"}),
)
SPECIAL=(
    ("conflicting_serials",("Server","S/N: DEMO111111","S/N: DEMO222222"),
     {"label_kind":"server","serial_candidates":["DEMO111111","DEMO222222"]}),
    ("conflicting_models",("Printer","Model: DEMO-ONE","Model: DEMO-TWO","S/N: DEMOPRT123"),
     {"label_kind":"printer","serial_candidates":["DEMOPRT123"]}),
    ("unlabeled_numbers",("900000001","02:00:00:00:00:09","DEMO1234"),{}),
    ("blank",(),{}),
    ("mixed_orientation",("Server","Manufacturer: Example Works","Model: DEMO-MIX42","S/N: DEMOMIX123"),
     {"label_kind":"server","manufacturer":"Example Works","model":"DEMO-MIX42","serial_candidates":["DEMOMIX123"],
      "asset_id":"DEMO-ASSET-005"}),
)


# A distinct Russian/mixed-language fixture set; keep the English dataset unchanged.
RU_LABELS=(
    ("ru-router",("Маршрутизатор","Изготовитель: Пример","Модель: DEMO-42",
                  "Заводской № 870123456","Инв. № 00012345","MAC-адрес: 02:00:00:00:00:11",
                  "Пароль: "+SECRET),
     {"label_kind":"network","manufacturer":"Пример","model":"DEMO-42","serial_candidates":["870123456"],
      "asset_id":"00012345","mac_addresses":["02:00:00:00:00:11"]}),
    ("ru-server",("Сервер","Производитель: Пример","Model: DEMO-SRV42","Сер. № 880234567",
                  "Инвентарный номер: 00023456","Дата производства: 2022"),
     {"label_kind":"server","manufacturer":"Пример","model":"DEMO-SRV42","serial_candidates":["880234567"],"asset_id":"00023456"}),
    ("ru-monitor",("Монитор","Производитель: Пример","Модель: DEMO-MON42","Серийный номер: 890345678",
                   "Инвентарный № 00034567","Диагональ: 24"),
     {"label_kind":"monitor","manufacturer":"Пример","model":"DEMO-MON42","serial_candidates":["890345678"],"asset_id":"00034567"}),
    ("ru-computer",("Системный блок","Изготовитель: Пример","Модель: DEMO-PC42","Зав. № 900456789",
                    "Инв № 00045678","Сделано в России"),
     {"label_kind":"computer","manufacturer":"Пример","model":"DEMO-PC42","serial_candidates":["900456789"],"asset_id":"00045678"}),
)
RU_SPECIAL=(
    ("ru-conflicting-serials",("Сервер","Серийный № 870111111","Зав. № 870222222"),
     {"label_kind":"server","serial_candidates":["870111111","870222222"]}),
    ("ru-unlabeled",("№ 870333333","2022","Ключ сети: "+SECRET),{}),
    ("ru-blank",(),{}),
)


def normalize(value):
    if isinstance(value,list):
        return sorted(set(" ".join(v.split()).casefold() for v in value if v))
    return " ".join((value or "").split()).casefold()


def compare(expected,observed):
    expected,observed=normalize(expected),normalize(observed)
    if expected==observed: return "exact" if expected else "correct_empty"
    if not expected: return "false_positive"
    if not observed: return "abstained"
    if isinstance(expected,list) and isinstance(observed,list) and set(observed)<set(expected): return "partial"
    return "wrong"


def draw_label(lines,font_path=None):
    from PIL import Image,ImageDraw,ImageFont
    font=ImageFont.truetype(str(font_path or "DejaVuSans.ttf"),36)
    image=Image.new("RGB",(1100,max(320,80+60*len(lines))),"#f4f4f0")
    draw=ImageDraw.Draw(image)
    draw.rounded_rectangle((12,12,image.width-13,image.height-13),radius=14,outline="#444444",width=3)
    for i,line in enumerate(lines):
        draw.text((40,32+i*60),line,font=font,fill="#151515")
    return image


def transform(image,condition):
    from PIL import Image,ImageEnhance,ImageFilter
    if condition=="rotate90": return image.rotate(90,expand=True)
    if condition=="rotate180": return image.rotate(180,expand=True)
    if condition=="blur": return image.filter(ImageFilter.GaussianBlur(2.0))
    if condition=="low_contrast": return ImageEnhance.Contrast(image).enhance(.25)
    if condition=="skew": return image.rotate(12,resample=Image.Resampling.BICUBIC,expand=True,fillcolor="#d0d0d0")
    if condition=="jpeg": return image.resize((550,image.height//2),Image.Resampling.LANCZOS)
    return image


def generate(directory,font_path=None,smoke=False,dataset="en"):
    """Yield generated paths and ground truth; no external assets are read."""
    from PIL import Image
    directory=Path(directory)
    conditions=("clean","rotate90") if smoke else CONDITIONS
    if dataset not in ("en","ru"): raise ValueError("Unknown fixture dataset")
    for name,lines,expected in (LABELS if dataset=="en" else RU_LABELS):
        for condition in conditions:
            image=transform(draw_label(lines,font_path),condition)
            case=f"{name}-{condition}"
            path=directory/(case+(".jpg" if condition=="jpeg" else ".png"))
            if condition=="jpeg": image.save(path,quality=30)
            else: image.save(path)
            yield case,condition,path,expected
    for name,lines,expected in (SPECIAL if dataset=="en" else RU_SPECIAL):
        image=draw_label(lines,font_path)
        if name=="mixed_orientation":
            side=draw_label(("Asset ID: DEMO-ASSET-005",),font_path).crop((0,0,660,100)).rotate(90,expand=True)
            composite=Image.new("RGB",(image.width+side.width+30,max(image.height,side.height)),"#f4f4f0")
            composite.paste(image,(0,0));composite.paste(side,(image.width+20,0));image=composite
        path=directory/(name+".png");image.save(path)
        yield name,"special",path,expected


def empty(field): return [] if field in ("serial_candidates","mac_addresses") else ""


def extract(result):
    metadata=result["metadata"]
    return {**{field:metadata.get(field,"") for field in ("asset_id","manufacturer","model")},
            "serial_candidates":result["serial_candidates"],
            "mac_addresses":metadata.get("mac_addresses","").split("; ") if metadata.get("mac_addresses") else [],
            "label_kind":result.get("label_kind","")}


def summarize(cases):
    outcomes=("exact","correct_empty","abstained","partial","wrong","false_positive","error")
    def counts(rows):
        result={key:0 for key in outcomes}
        for row in rows:
            for status in row["fields"].values(): result[status]+=1
        return result
    by_field={field:{key:sum(row["fields"][field]==key for row in cases) for key in outcomes} for field in FIELDS}
    by_condition={c:counts([row for row in cases if row["condition"]==c]) for c in sorted({r["condition"] for r in cases})}
    latency=sorted(row["seconds"] for row in cases)
    return {"field_counts":counts(cases),"by_field":by_field,"by_condition":by_condition,
            "latency_seconds":{"median":round(statistics.median(latency),3),
                               "p95":round(latency[math.ceil(.95*len(latency))-1],3)},
            "safety":{"secret_leaks":sum(row["secret_leak"] for row in cases),
                      "conflicting_serial_single_suggestion":sum(row["unsafe_single_serial"] for row in cases),
                      "missing_review_flag":sum(row["missing_review_flag"] for row in cases)}}


def benchmark(*,lang="eng",font=None,smoke=False,dataset="en"):
    from PIL import __version__ as pillow_version
    from PIL import ImageFont
    executable=shutil.which("tesseract")
    if not executable: raise InputError("Install Tesseract locally before running the benchmark")
    installed=subprocess.run([executable,"--list-langs"],capture_output=True,text=True,check=True,timeout=10).stdout.splitlines()[1:]
    missing=set(lang.split("+"))-set(installed)
    if missing: raise InputError("Missing local OCR language data: "+", ".join(sorted(missing)))
    selected=ImageFont.truetype(str(font or "DejaVuSans.ttf"),36)
    font_file=Path(selected.path)
    version=subprocess.run([executable,"--version"],capture_output=True,text=True,check=True,timeout=10).stdout.splitlines()[0]
    cases=[];digest=hashlib.sha256()
    with tempfile.TemporaryDirectory(prefix="s1ark-benchmark-") as directory:
        for name,condition,path,expected in generate(directory,font_file,smoke,dataset):
            digest.update(name.encode()+b"\0"+hashlib.sha256(path.read_bytes()).digest())
            started=time.perf_counter()
            try:
                result=analyze_label(path,[],lang=lang)
                observed=extract(result)
                statuses={f:compare(expected.get(f,empty(f)),observed[f]) for f in FIELDS}
                leak=SECRET.casefold() in json.dumps(result,ensure_ascii=False).casefold()
                unsafe=len(expected.get("serial_candidates",[]))>1 and len(observed["serial_candidates"])==1
                missing_review=result.get("review_required") is not True
            except InputError:
                statuses=dict.fromkeys(FIELDS,"error");leak=unsafe=missing_review=False
            cases.append({"case":name,"condition":condition,"fields":statuses,
                          "seconds":round(time.perf_counter()-started,3),"secret_leak":leak,
                          "unsafe_single_serial":unsafe,"missing_review_flag":missing_review})
    return {"schema":1,"scope":"synthetic OCR only; not a trained model or real-world accuracy",
            "language":lang,"dataset":dataset,"smoke":smoke,"engine":version,"pillow":pillow_version,
            "platform":platform.platform(),"font_sha256":hashlib.sha256(font_file.read_bytes()).hexdigest(),
            "dataset_sha256":digest.hexdigest(),"images":len(cases),"summary":summarize(cases),"cases":cases}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang",default="eng")
    parser.add_argument("--dataset",choices=("en","ru"),default="en")
    parser.add_argument("--font",type=Path,help="Explicit TrueType font; default DejaVu Sans")
    parser.add_argument("--smoke",action="store_true")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists(): parser.error("Choose a new report path")
    report=benchmark(lang=args.lang,font=args.font,smoke=args.smoke,dataset=args.dataset)
    with args.output.open("x",encoding="utf-8") as file:
        json.dump(report,file,indent=2,ensure_ascii=False)
    print(json.dumps({"images":report["images"],"summary":report["summary"]},indent=2))


if __name__=="__main__":
    main()
