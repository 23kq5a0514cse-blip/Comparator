from flask import Flask, request, render_template_string
import pdfplumber
import fitz
import re
import os
from rapidfuzz import fuzz

# =========================================================
# FLASK CONFIG
# =========================================================

app = Flask(__name__)

app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024

UPLOAD_FOLDER = "uploads"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# =========================================================
# APPOINTMENT COMPARATOR
# =========================================================

class AppointmentComparator:

    def __init__(self):

        # -------------------------------------------------
        # PATIENT ROW REGEX
        # -------------------------------------------------

        self.patient_pattern = re.compile(
            r"^\s*(\d+)\.\s+"
            r"([0-9: ]+[AP]M)\s+"
            r"(\d+)\s+"
            r"(.+?)\s+"
            r"(\d{2}/\d{2}/\d{4})\s+"
            r"(OP|NP)\s+"
            r"(\d{3}-\d{3}-\d{4})\s+"
            r"(.+)$"
        )

    # =====================================================
    # EXTRACT PDF TEXT
    # =====================================================

    def extract(self, path):

        full_text = []

        # -------------------------------------------------
        # PDFPLUMBER EXTRACTION
        # -------------------------------------------------

        try:

            with pdfplumber.open(path) as pdf:

                for page in pdf.pages:

                    text = page.extract_text()

                    if text:
                        full_text.append(text)

        except Exception as e:

            print("pdfplumber extraction error:", e)

        # -------------------------------------------------
        # PYMUPDF EXTRACTION + ANNOTATIONS
        # -------------------------------------------------

        try:

            doc = fitz.open(path)

            for page in doc:

                page_text = page.get_text("text")

                annotations = []

                annot = page.first_annot

                while annot:

                    try:

                        info = annot.info

                        content = info.get("content", "")

                        if content:
                            annotations.append(content)

                    except:
                        pass

                    annot = annot.next

                combined = (
                    page_text
                    + "\n"
                    + "\n".join(annotations)
                )

                full_text.append(combined)

        except Exception as e:

            print("pymupdf extraction error:", e)

        return "\n".join(full_text)

    # =====================================================
    # NORMALIZE VISIT REASON
    # =====================================================

    def normalize_reason(self, text):

        text = text.lower()

        # -------------------------------------------------
        # COMMON MEDICAL NORMALIZATION
        # -------------------------------------------------

        replacements = {

            "f/u": "followup",
            "follow up": "followup",
            "follow-up": "followup",
            "fu": "followup",

            "inj": "injection",

            "month": "mo",
            "months": "mo",

            "week": "wk",
            "weeks": "wk",

            "bb injection": "injection bb",
            "prolia bb": "prolia injection bb",

            "followup followup": "followup",

            "r knee": "right knee",
            "l knee": "left knee",

        }

        for k, v in replacements.items():

            text = text.replace(k, v)

        # -------------------------------------------------
        # REMOVE SPECIAL CHARS
        # -------------------------------------------------

        text = re.sub(r"[^a-z0-9 ]", " ", text)

        # -------------------------------------------------
        # REMOVE EXTRA SPACES
        # -------------------------------------------------

        text = re.sub(r"\s+", " ", text).strip()

        # -------------------------------------------------
        # TOKENIZE
        # -------------------------------------------------

        words = text.split()

        # -------------------------------------------------
        # REMOVE DUPLICATES
        # -------------------------------------------------

        words = list(set(words))

        # -------------------------------------------------
        # SORT WORDS
        # -------------------------------------------------

        words.sort()

        # -------------------------------------------------
        # FINAL NORMALIZED STRING
        # -------------------------------------------------

        normalized = " ".join(words)

        return normalized

    # =====================================================
    # SMART REASON COMPARISON
    # =====================================================

    def reasons_are_same(self, old_reason, new_reason):

        old_normalized = self.normalize_reason(old_reason)

        new_normalized = self.normalize_reason(new_reason)

        # -------------------------------------------------
        # EXACT MATCH
        # -------------------------------------------------

        if old_normalized == new_normalized:

            return True

        # -------------------------------------------------
        # FUZZY MATCH
        # -------------------------------------------------

        similarity = fuzz.ratio(
            old_normalized,
            new_normalized
        )

        return similarity >= 90

    # =====================================================
    # PARSE PATIENTS
    # =====================================================

    def parse(self, text):

        patients = {}

        # -------------------------------------------------
        # SPLIT INTO PATIENT BLOCKS
        # -------------------------------------------------

        blocks = re.split(
            r'(?=\s*\d+\.\s+[0-9: ]+[AP]M\s+\d+\s+)',
            text
        )

        for block in blocks:

            block = block.strip()

            if not block:
                continue

            try:

                lines = block.splitlines()

                first_line = lines[0].strip()

                match = self.patient_pattern.match(first_line)

                if not match:
                    continue

                no, time, chart, name, date, pt, phone, first_reason = match.groups()

                # -------------------------------------------------
                # VISIT REASON EXTRACTION
                # -------------------------------------------------

                reason_parts = [first_reason.strip()]

                for line in lines[1:]:

                    clean = line.strip()

                    lower = clean.lower()

                    # -------------------------------------------------
                    # STOP AT DOB
                    # -------------------------------------------------

                    if "dob:" in lower:
                        break

                    # -------------------------------------------------
                    # IGNORE JUNK / HEADERS
                    # -------------------------------------------------

                    ignore_patterns = [

                        "insurance",
                        "copay",
                        "subscriber",
                        "group no",
                        "patient balance",
                        "acct balance",
                        "missing referral",
                        "schedule",
                        "facility",
                        "phone",
                        "chart no",
                        "visit reason",
                        "app date",
                        "time",
                        "name",
                        "no ",
                        "ecw",

                    ]

                    should_ignore = any(
                        x in lower
                        for x in ignore_patterns
                    )

                    if should_ignore:
                        continue

                    if not clean:
                        continue

                    # -------------------------------------------------
                    # VALID CONTINUATION
                    # -------------------------------------------------

                    reason_parts.append(clean)

                # -------------------------------------------------
                # FINAL REASON
                # -------------------------------------------------

                final_reason = " ".join(reason_parts)

                final_reason = re.sub(
                    r"\s+",
                    " ",
                    final_reason
                ).strip()

                uid = chart.strip()

                patients[uid] = {

                    "no": int(no),
                    "time": time.strip(),
                    "chart": chart.strip(),
                    "name": name.strip(),
                    "date": date.strip(),
                    "reason": final_reason,

                }

            except Exception as e:

                print("Parse error:", e)

        return patients

    # =====================================================
    # COMPARE SCHEDULES
    # =====================================================

    def compare(self, old, new):

        old_keys = set(old.keys())

        new_keys = set(new.keys())

        # -------------------------------------------------
        # ADDED PATIENTS
        # -------------------------------------------------

        added = sorted(
            [new[k] for k in (new_keys - old_keys)],
            key=lambda x: x["no"]
        )

        # -------------------------------------------------
        # CANCELLED PATIENTS
        # -------------------------------------------------

        cancelled = sorted(
            [old[k] for k in (old_keys - new_keys)],
            key=lambda x: x["no"]
        )

        # -------------------------------------------------
        # VISIT REASON CHANGED
        # -------------------------------------------------

        changed = []

        # -------------------------------------------------
        # TIME CHANGED
        # -------------------------------------------------

        moved = []

        for k in (old_keys & new_keys):

            old_patient = old[k]

            new_patient = new[k]

            # -------------------------------------------------
            # VISIT REASON CHANGED
            # -------------------------------------------------

            if not self.reasons_are_same(

                old_patient["reason"],
                new_patient["reason"]

            ):

                changed.append({

                    "old": old_patient,
                    "new": new_patient

                })

            # -------------------------------------------------
            # TIME CHANGED
            # -------------------------------------------------

            if old_patient["time"] != new_patient["time"]:

                moved.append({

                    "old": old_patient,
                    "new": new_patient

                })

        # -------------------------------------------------
        # SORT
        # -------------------------------------------------

        changed = sorted(
            changed,
            key=lambda x: x["old"]["no"]
        )

        moved = sorted(
            moved,
            key=lambda x: x["old"]["no"]
        )

        return added, cancelled, changed, moved


# =========================================================
# INSTANCE
# =========================================================

cmp = AppointmentComparator()

# =========================================================
# HTML UI
# =========================================================

HTML = """

<!DOCTYPE html>

<html>

<head>

<title>AI Doctor Schedule Comparator</title>

<style>

body{
    background:#0f172a;
    color:white;
    font-family:Arial;
    padding:20px;
}

.container{
    width:95%;
    margin:auto;
}

.card{
    background:#1e293b;
    margin-top:20px;
    padding:20px;
    border-radius:12px;
}

.summary{
    border:1px solid #334155;
    background:#111827;
}

table{
    width:100%;
    border-collapse:collapse;
    margin-top:10px;
}

th,td{
    border:1px solid #334155;
    padding:8px;
    text-align:left;
}

th{
    background:#2563eb;
}

button{
    background:#22c55e;
    color:white;
    border:none;
    padding:12px 25px;
    cursor:pointer;
    font-weight:bold;
    border-radius:8px;
    margin-top:10px;
}

button:hover{
    opacity:0.9;
}

input{
    padding:10px;
    margin-top:5px;
}

.added{
    color:#4ade80;
}

.cancelled{
    color:#f87171;
}

.changed{
    color:#facc15;
}

.moved{
    color:#38bdf8;
}

.zero{
    color:#94a3b8;
    font-weight:bold;
}

h1{
    color:#60a5fa;
}

</style>

</head>

<body>

<div class="container">

<h1>
📄 Najam Doctor Schedule Comparator
</h1>

<form method="POST" enctype="multipart/form-data">

<p>Old Reviewed Schedule PDF</p>

<input type="file" name="old_pdf" required>

<p>New Downloaded Schedule PDF</p>

<input type="file" name="new_pdf" required>

<br>

<button type="submit">
Compare Schedules
</button>

</form>

{% if compared %}

<!-- SUMMARY -->

<div class="card summary">

<h2>📊 Summary</h2>

<p class="added">
➕ Added Patients:
<b>{{added|length}}</b>
</p>

<p class="cancelled">
❌ Cancelled Patients:
<b>{{cancelled|length}}</b>
</p>

<p class="changed">
🔁 Visit Reason Changes:
<b>{{changed|length}}</b>
</p>

<p class="moved">
⏰ Appointment Time Changes:
<b>{{moved|length}}</b>
</p>

</div>

<!-- ADDED -->

<div class="card">

<h2 class="added">
➕ Added Patients
</h2>

{% if added|length == 0 %}

<p class="zero">
0 Added Patients
</p>

{% else %}

<table>

<tr>
<th>No</th>
<th>Name</th>
<th>Time</th>
<th>Chart</th>
<th>Visit Reason</th>
</tr>

{% for p in added %}

<tr>
<td>{{p.no}}</td>
<td>{{p.name}}</td>
<td>{{p.time}}</td>
<td>{{p.chart}}</td>
<td>{{p.reason}}</td>
</tr>

{% endfor %}

</table>

{% endif %}

</div>

<!-- CANCELLED -->

<div class="card">

<h2 class="cancelled">
❌ Cancelled Patients
</h2>

{% if cancelled|length == 0 %}

<p class="zero">
0 Cancelled Patients
</p>

{% else %}

<table>

<tr>
<th>No</th>
<th>Name</th>
<th>Time</th>
<th>Chart</th>
<th>Visit Reason</th>
</tr>

{% for p in cancelled %}

<tr>
<td>{{p.no}}</td>
<td>{{p.name}}</td>
<td>{{p.time}}</td>
<td>{{p.chart}}</td>
<td>{{p.reason}}</td>
</tr>

{% endfor %}

</table>

{% endif %}

</div>

<!-- CHANGED -->

<div class="card">

<h2 class="changed">
🔁 Visit Reason Changes
</h2>

{% if changed|length == 0 %}

<p class="zero">
0 Visit Reason Changes
</p>

{% else %}

<table>

<tr>
<th>Name</th>
<th>Chart</th>
<th>Old Reason</th>
<th>New Reason</th>
</tr>

{% for p in changed %}

<tr>
<td>{{p.old.name}}</td>
<td>{{p.old.chart}}</td>
<td>{{p.old.reason}}</td>
<td>{{p.new.reason}}</td>
</tr>

{% endfor %}

</table>

{% endif %}

</div>

<!-- MOVED -->

<div class="card">

<h2 class="moved">
⏰ Appointment Time Changes
</h2>

{% if moved|length == 0 %}

<p class="zero">
0 Appointment Time Changes
</p>

{% else %}

<table>

<tr>
<th>Name</th>
<th>Chart</th>
<th>Old Time</th>
<th>New Time</th>
</tr>

{% for p in moved %}

<tr>
<td>{{p.old.name}}</td>
<td>{{p.old.chart}}</td>
<td>{{p.old.time}}</td>
<td>{{p.new.time}}</td>
</tr>

{% endfor %}

</table>

{% endif %}

</div>

{% endif %}

</div>

</body>

</html>

"""

# =========================================================
# ROUTE
# =========================================================

@app.route("/", methods=["GET", "POST"])

def index():

    if request.method == "POST":

        old_file = request.files["old_pdf"]

        new_file = request.files["new_pdf"]

        old_path = os.path.join(
            UPLOAD_FOLDER,
            old_file.filename
        )

        new_path = os.path.join(
            UPLOAD_FOLDER,
            new_file.filename
        )

        old_file.save(old_path)

        new_file.save(new_path)

        # -------------------------------------------------
        # EXTRACT TEXT
        # -------------------------------------------------

        old_text = cmp.extract(old_path)

        new_text = cmp.extract(new_path)

        # -------------------------------------------------
        # PARSE
        # -------------------------------------------------

        old_data = cmp.parse(old_text)

        new_data = cmp.parse(new_text)

        # -------------------------------------------------
        # COMPARE
        # -------------------------------------------------

        added, cancelled, changed, moved = cmp.compare(

            old_data,
            new_data

        )

        return render_template_string(

            HTML,

            added=added,
            cancelled=cancelled,
            changed=changed,
            moved=moved,

            compared=True

        )

    return render_template_string(

        HTML,

        compared=False

    )

# =========================================================
# MAIN
# =========================================================

if __name__ == "__main__":

    port = int(
        os.environ.get("PORT", 10000)
    )

    app.run(
        host="0.0.0.0",
        port=port,
        debug=True
    )