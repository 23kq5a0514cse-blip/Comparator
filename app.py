from flask import Flask, request, render_template_string
import pdfplumber
import re
import os

app = Flask(__name__)

# 🔐 limit file size
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024  # 10MB

UPLOAD_FOLDER = "uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)


# ---------------- CORE LOGIC ----------------
class AppointmentComparator:
    def __init__(self):
        self.pattern = re.compile(
            r"NO\s+(\d+)\s+"
            r"Time\s+([0-9:AMP ]+)\s+"
            r"ChartNo\s+(\d+)\s+"
            r"Name\s+(.+?)\s+"
            r"AppDate\s+([0-9/]+).*?"
            r"Visit\s+Reason\s+(.+?)\s+"
            r"DOB:",
            re.DOTALL | re.IGNORECASE,
        )

    def extract(self, path):
        text = []

        with pdfplumber.open(path) as pdf:
            for p in pdf.pages:
                t = p.extract_text()

                if t:
                    text.append(t)

        return "\n".join(text)

    def parse(self, text):
        data = {}

        matches = self.pattern.findall(text)

        for m in matches:
            no, time, chart, name, date, reason = m

            uid = f"{chart}_{name.strip().lower()}"

            data[uid] = {
                "no": int(no),
                "time": time.strip(),
                "chart": chart.strip(),
                "name": name.strip(),
                "date": date.strip(),
                "reason": reason.strip(),
            }

        return data

    def compare(self, old, new):

        old_keys = set(old.keys())
        new_keys = set(new.keys())

        # ---------------- ADDED ----------------
        added = [new[k] for k in (new_keys - old_keys)]

        # sort added patients by ascending S.No
        added = sorted(added, key=lambda x: x["no"])

        # ---------------- CANCELLED ----------------
        cancelled = [old[k] for k in (old_keys - new_keys)]

        cancelled = sorted(cancelled, key=lambda x: x["no"])

        # ---------------- VISIT REASON CHANGED ----------------
        changed = []

        for k in (old_keys & new_keys):

            old_reason = old[k]["reason"].strip().lower()
            new_reason = new[k]["reason"].strip().lower()

            if old_reason != new_reason:

                changed.append({
                    "old": old[k],
                    "new": new[k]
                })

        changed = sorted(changed, key=lambda x: x["old"]["no"])

        return added, cancelled, changed


cmp = AppointmentComparator()


# ---------------- HTML UI ----------------
HTML = """
<!DOCTYPE html>
<html>

<head>
<title>Appointment Comparator</title>

<style>

body {
    font-family: Arial;
    background:#0f172a;
    color:white;
}

.container {
    width:90%;
    margin:auto;
    padding:20px;
}

.card {
    background:#1e293b;
    padding:20px;
    margin-top:20px;
    border-radius:10px;
}

.summary-box {
    background:#111827;
    padding:20px;
    border-radius:10px;
    margin-top:20px;
    border:1px solid #334155;
}

table {
    width:100%;
    border-collapse:collapse;
    margin-top:10px;
}

th, td {
    border:1px solid #334155;
    padding:8px;
    text-align:left;
}

th {
    background:#2563eb;
}

button {
    padding:10px 20px;
    margin-top:10px;
    cursor:pointer;
    background:#22c55e;
    border:none;
    color:white;
    font-weight:bold;
}

.zero {
    color:#94a3b8;
    font-weight:bold;
}

</style>
</head>

<body>

<div class="container">

<h2>📄 Doctor Appointment Comparator</h2>

<form method="post" enctype="multipart/form-data">
    <input type="file" name="old_pdf" required>
    <input type="file" name="new_pdf" required>
    <button type="submit">Compare</button>
</form>

{% if compared %}

<!-- SUMMARY -->
<div class="summary-box">

<h3>📊 Output Summary</h3>

<p>
<b>Added Patients:</b>
{{ added|length }}
</p>

<p>
<b>Cancelled Patients:</b>
{{ cancelled|length }}
</p>

<p>
<b>Visit Reason Changes:</b>
{{ changed|length }}
</p>

</div>

<!-- ADDED -->
<div class="card">

<h3>➕ Added Patients</h3>

{% if added|length == 0 %}

<p class="zero">0 Added Patients</p>

{% else %}

<table>

<tr>
<th>No</th>
<th>Name</th>
<th>Time</th>
<th>Chart</th>
<th>Date</th>
<th>Reason</th>
</tr>

{% for p in added %}

<tr>
<td>{{p.no}}</td>
<td>{{p.name}}</td>
<td>{{p.time}}</td>
<td>{{p.chart}}</td>
<td>{{p.date}}</td>
<td>{{p.reason}}</td>
</tr>

{% endfor %}

</table>

{% endif %}

</div>


<!-- CANCELLED -->
<div class="card">

<h3>❌ Cancelled Patients</h3>

{% if cancelled|length == 0 %}

<p class="zero">0 Cancelled Patients</p>

{% else %}

<table>

<tr>
<th>No</th>
<th>Name</th>
<th>Time</th>
<th>Chart</th>
<th>Date</th>
<th>Reason</th>
</tr>

{% for p in cancelled %}

<tr>
<td>{{p.no}}</td>
<td>{{p.name}}</td>
<td>{{p.time}}</td>
<td>{{p.chart}}</td>
<td>{{p.date}}</td>
<td>{{p.reason}}</td>
</tr>

{% endfor %}

</table>

{% endif %}

</div>


<!-- CHANGED -->
<div class="card">

<h3>🔁 Visit Reason Changed</h3>

{% if changed|length == 0 %}

<p class="zero">0 Visit Reason Changes</p>

{% else %}

<table>

<tr>
<th>No</th>
<th>Name</th>
<th>Chart</th>
<th>Old Reason</th>
<th>New Reason</th>
</tr>

{% for p in changed %}

<tr>
<td>{{p.old.no}}</td>
<td>{{p.old.name}}</td>
<td>{{p.old.chart}}</td>
<td>{{p.old.reason}}</td>
<td>{{p.new.reason}}</td>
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


# ---------------- ROUTE ----------------
@app.route("/", methods=["GET", "POST"])
def index():

    if request.method == "POST":

        old_file = request.files["old_pdf"]
        new_file = request.files["new_pdf"]

        old_path = os.path.join(UPLOAD_FOLDER, old_file.filename)
        new_path = os.path.join(UPLOAD_FOLDER, new_file.filename)

        old_file.save(old_path)
        new_file.save(new_path)

        old_text = cmp.extract(old_path)
        new_text = cmp.extract(new_path)

        old_data = cmp.parse(old_text)
        new_data = cmp.parse(new_text)

        added, cancelled, changed = cmp.compare(old_data, new_data)

        return render_template_string(
            HTML,
            added=added,
            cancelled=cancelled,
            changed=changed,
            compared=True
        )

    return render_template_string(
        HTML,
        compared=False
    )


# ---------------- RENDER ENTRY ----------------
if __name__ == "__main__":

    port = int(os.environ.get("PORT", 10000))

    app.run(
        host="0.0.0.0",
        port=port
    )