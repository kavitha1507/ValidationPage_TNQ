from flask import Flask, render_template, request
import pandas as pd
import os
import re
import html
import boto3
from flask import Flask





app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = 'uploads/'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

def load_excel_config(file_path):
    df = pd.read_excel(file_path)
    df.columns = df.columns.str.strip().str.replace(r'[\r\n]+', ' ', regex=True)
    return df

def parse_sql_dump(file_path):
    with open(file_path, 'r') as file:
        sql_data = file.read()
    return sql_data
    
def extract_attr_value(lines, key):
    return next(
        (line.split(',')[2].strip().strip("'")
         for line in lines if key in line),
        ''
    )

def fetch_data_from_sql_dump(jid, sql_dump):
    db_row = {}
    attributes_lines = []  # Ensure it's always defined

    try:
        # --- Parse Journals Data ---
        if "INSERT INTO `pcv3_elsevier_books`.`Journals`" in sql_dump:
            sql_dump_journals = sql_dump.split("INSERT INTO `pcv3_elsevier_books`.`Journals`")[1]
            journals_parts = sql_dump_journals.split("VALUES")[1].strip()
            journals_values = journals_parts.strip('();').split(',')

            db_row['JID'] = journals_values[0].strip().strip("'")
            db_row['Expansion'] = journals_values[3].strip().strip('"').strip("'")

        # --- Parse journal_attributes Data ---
        if "INSERT INTO `pcv3_elsevier_books`.`journal_attributes`" in sql_dump:
            sql_dump_attributes = sql_dump.split("INSERT INTO `pcv3_elsevier_books`.`journal_attributes`")[1]
            attributes_lines = sql_dump_attributes.split("VALUES")[1].strip().split("),")

            # Define mapping for easier access
            attribute_map = {
                'editionNumber': 'editionNumber',
                'cslStylePath': 'cslStylePath',
                'coverImagePath': 'coverImagePath',
                'showAnnotatePdf': 'showAnnotatePdf',
                'projectManagerName': 'projectManagerName',
                'footNoteConfig.footNoteStyle.textFn.labelType': 'textFn.labelType',
                'footNoteConfig.footNoteStyle.articleFn.labelType': 'articleFn.labelType',
                'frontMatterRenderStyle.affiliation.labelType': 'affiliation.labelType',
                'frontMatterRenderStyle.footnote.labelType': 'footnote.labelType',
                'citationStyle.reference.default.style': 'reference.default.style',
                'footNoteConfig.footNoteStyle.tableFn.labelType': 'tableFn.labelType',
                'citationStyle.figure.label': 'figure.label'
            }

            # Extract known fields
            for line in attributes_lines:
                values = line.strip().strip('();').split(',')
                if len(values) < 3:
                    continue

                attr_key = values[1].strip().strip("'")
                attr_value = values[2].strip().strip("'")

                if attr_key in attribute_map:
                    db_row[attribute_map[attr_key]] = attr_value

     # --- Parse journal_workflow Data ---
        # We map role_ids 1->AU, 2->ED, 3->MC and always output 3-slot string like "AU-ED-MC" or "AU--MC"
        if "INSERT INTO `pcv3_elsevier_books`.`journal_workflow`" in sql_dump:
            try:
                sql_dump_workflow = sql_dump.split("INSERT INTO `pcv3_elsevier_books`.`journal_workflow`")[1]
                workflow_lines = sql_dump_workflow.split("VALUES")[1].strip().split("),")

                role_ids_set = set()
                # Clean jid for comparison
                jid_comp = jid.replace(' ', '').strip()
                for line in workflow_lines:
                    values = line.strip().strip('();').split(',')
                    if len(values) < 3:
                        continue
                    # values[1] holds the jid in the insert line, possibly with quotes/spaces
                    raw_jid = values[1].strip().strip("'").replace(' ', '')
                    if jid_comp and raw_jid and jid_comp != raw_jid:
                        # not the JID we're interested in; skip
                        continue
                    # parse role_id
                    try:
                        role_id = int(values[2])
                        role_ids_set.add(role_id)
                    except Exception:
                        continue

                # store roles list (sorted by role id)
                db_row['workflow_roles'] = sorted(list(role_ids_set))

                role_map = {1: 'AU', 2: 'ED', 3: 'MC'}
                # build three-slot workflow based on role presence in slots 1,2,3
                slots = []
                for rid in (1, 2, 3):
                    slots.append(role_map[rid] if rid in role_ids_set else '')
                # join with '-' (this will produce "AU-ED-MC" or "AU--MC")
                db_row['workflow_string'] = '-'.join(slots)
            except Exception:
                db_row['workflow_roles'] = []
                db_row['workflow_string'] = ''



        # --- Fallback logic using next() ---
        def safe_extract(attr_name):
            return next(
                (line.split(',')[2].strip().strip("'") for line in attributes_lines if attr_name in line),
                ''
            )

        for original_key, mapped_key in {
            'coverImagePath': 'coverImagePath',
            'showAnnotatePdf': 'showAnnotatePdf',
            'footNoteConfig.footNoteStyle.textFn.labelType': 'textFn.labelType',
            'footNoteConfig.footNoteStyle.articleFn.labelType': 'articleFn.labelType',
            'frontMatterRenderStyle.affiliation.labelType': 'affiliation.labelType',
            'frontMatterRenderStyle.footnote.labelType': 'footnote.labelType',
            'citationStyle.reference.default.style': 'reference.default.style',
            'footNoteConfig.footNoteStyle.tableFn.labelType': 'tableFn.labelType',
            'citationStyle.figure.label': 'figure.label'
        }.items():
          if mapped_key not in db_row:
                db_row[mapped_key] = safe_extract(original_key)

    except Exception as e:
        print(f"Error parsing SQL: {e}")

    return db_row



def normalize_value(val):
    if pd.isna(val):
        return ''
    if isinstance(val, float) and val.is_integer():
        return str(int(val))  # Convert 1.0 → '1'
    return ' '.join(str(val).split())
    
def normalize_value(val):
    if pd.isna(val) or str(val).strip().upper() in ['NA', '']:
        return 'NA'
    return ' '.join(str(val).split())

def escape_for_db(text):
    if not isinstance(text, str):
        return text

    replacements = {
        "'": "\\'",
        "®": "&#xae;",
        "–": "&#x2013;",
        "’": "\\'",
        "“": "&ldquo;",
        "”": "&rdquo;",
        "©": "&#xa9;",
        "™": "&#x2122;"
    }

    for char, html_entity in replacements.items():
        text = text.replace(char, html_entity)

    return text

equivalence_map = {
    'number': {'numbered'},
    'numbered': {'numbered'},
    'alphabet': {'alphabetic', 'alphabets'},
    'alphabetic': {'alphabetic', 'alphabets'},
    'alphabets': {'alphabetic', 'alphabets'},
    'fig.': {'fig'},
    'fig./figs.': {'fig'},
    'figure': {'figure'},
    'online': {''},
    'nan':  {''}, # lowercase key for consistency
    'superscript': {'superscript'},
}
def normalize_equivalent(value):
    """Normalize a value to a standard for comparison."""
    value = value.strip().lower()
    return equivalence_map.get(value, value)  # return mapped or original


def compare_values(excel_row, db_row):
    comparison_results = []

    def normalize_value(val):
        import pandas as pd
        if pd.isna(val):
            return ''
        if isinstance(val, (int, float)):
            if isinstance(val, float) and val.is_integer():
                return str(int(val))
            return str(val)
        return ' '.join(str(val).strip().split())


    def normalize_for_comparison(val):
      return str(val).strip().lower()


    # --- Compare Formatted ISBN with JID (with space validation) ---
    excel_jid = normalize_value(excel_row['Formatted ISBN']).strip()
    db_jid_raw = db_row['JID']
    db_jid = normalize_value(db_jid_raw).strip()

    status = 'same' if excel_jid == db_jid else 'mismatch'

# Detect leading/trailing spaces in DB value
    if db_jid_raw != db_jid:
        error_msg = f"DB JID has leading/trailing spaces. Expected: '{excel_jid}', Found: '{db_jid_raw}'"
    elif status == 'mismatch':
        error_msg = f"Expected: '{excel_jid}'"
    else:
        error_msg = ''

    comparison_results.append({
    'Excel_key': 'Formatted ISBN',
    'Excel_value': excel_jid,
    'DB_value': db_jid_raw,
    'Status': status,
    'Error': error_msg
    })
        # Compare Book Title
    excel_title = normalize_value(excel_row['Book Title'])
    db_title = normalize_value(db_row['Expansion'])
    expected_title = escape_for_db(excel_title)

    title_status = 'same' if expected_title == db_title else 'mismatch'
    title_error = f"Expected: {expected_title}" if title_status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Book Title',
        'Excel_value': excel_title,
        'DB_value': db_title,
        'Status': title_status,
        'Error': title_error
    })

    # Compare Edition No.
    excel_edition = normalize_value(excel_row['Edition No.'])
    db_edition = normalize_value(db_row['editionNumber'])

    edition_status = 'same' if excel_edition == db_edition else 'mismatch'
    edition_error = f"Expected: {excel_edition}" if edition_status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Edition No.',
        'Excel_value': excel_edition,
        'DB_value': db_edition,
        'Status': edition_status,
        'Error': edition_error
    })

    # Reference Style
    reference_style_mapping = {
        'APA 7th': 'csl/elsevier-apa-7th-edition.csl',
        'Harvard': 'csl/elsevier-harvard.csl',
        'Vancouver Numbered': 'csl/elsevier-vancouver-numbered.csl',
        'Numbered': 'csl/elsevier-with-titles.csl',
        'AMA': 'csl/ama.csl',
        'Embellished_Vancouver': 'csl/elsevier-vancouver-embellish.csl',
        'Vancouver_nameAndYear': 'csl/elsevier-vancouver-author-date.csl',
        'APA': 'csl/apa.csl',
        'Saunders_nameAndYear':'csl/saunders-author.csl',
        'Saunders_numbered':'csl/saunders-number.csl',
        'ACS':'csl/acs.csl',
        'ACS_nameAndYear':'csl/acs-author-date.csl'
    }

    excel_ref = normalize_value(excel_row['Reference style (Numbered/Harvard/Vancouver Numbered/AMA/APA/Vancouver Name/Year)'])
    db_csl = normalize_value(db_row['cslStylePath'])
    expected_csl = reference_style_mapping.get(excel_ref, '')

    ref_status = 'same' if expected_csl == db_csl else 'mismatch'
    ref_error = f"Expected: {expected_csl}" if ref_status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Reference style',
        'Excel_value': excel_ref,
        'DB_value': db_csl,
        'Status': ref_status,
        'Error': ref_error
    })

# --- Compare Article/Chapter Footnote Style ---
    excel_value = str(excel_row.get('Article/Chapter title footnote citation style (Numbered/Alphabet/Symbol etc.)', ''))
    db_value = str(db_row.get('articleFn.labelType', ''))

    status = 'same' if normalize_for_comparison(excel_value) == normalize_for_comparison(db_value) else 'mismatch'
    error = f"Expected: {excel_value}" if status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Article/Chapter title footnote citation style',
        'Excel_value': excel_value,
        'DB_value': db_value,
        'Status': status,
        'Error': error
    })

# --- Compare Affiliation citation style Style ---
    excel_value = str(excel_row.get('Affiliation citation style (Numbered/Alphabet/Symbol etc.)', ''))
    db_value = str(db_row.get('affiliation.labelType', ''))

    # Normalize using mapping
    norm_excel = normalize_equivalent(excel_value)
    norm_db = normalize_equivalent(db_value)

    status = 'same' if norm_excel == norm_db else 'mismatch'
    error = f"Expected: {excel_value}" if status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Affiliation citation style',
        'Excel_value': excel_value,
        'DB_value': db_value,
        'Status': status,
        'Error': error
    })
    
# --- Compare Author footnote citation style ---
    excel_value = str(excel_row.get('Author footnote citation style (Numbered/Alphabet/Symbol etc.)', ''))
    db_value = str(db_row.get('footnote.labelType', ''))

     # Normalize using mapping
    norm_excel = normalize_equivalent(excel_value)
    norm_db = normalize_equivalent(db_value)


    status = 'same' if norm_excel == norm_db else 'mismatch'
    error = f"Expected: {excel_value}" if status == 'mismatch' else ''
    comparison_results.append({
        'Excel_key': 'Author footnote citation style',
        'Excel_value': excel_value,
        'DB_value': db_value,
        'Status': status,
        'Error': error
    })

# --- Compare Text footnote citation style ---
    excel_value = str(excel_row.get('Text footnote citation style (Numbered/Alphabet/Symbol etc.)', ''))
    db_value = str(db_row.get('textFn.labelType', ''))

    status = 'same' if normalize_for_comparison(excel_value) == normalize_for_comparison(db_value) else 'mismatch'
    error = f"Expected: {excel_value}" if status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Text footnote citation style',
        'Excel_value': excel_value,
        'DB_value': db_value,
        'Status': status,
        'Error': error
    })

# --- Compare Reference citation style ---
    excel_value = str(excel_row.get('Reference citation style (Super-script/Online)', '')).strip()
    db_value = str(db_row.get('reference.default.style', '')).strip()

    # Special case: treat "Online" in Excel as same as '' in DB
    if excel_value.lower() == "online" or excel_value.lower() == "nan" and db_value == "":
        norm_excel = norm_db = "online"
    else:
        norm_excel = normalize_equivalent(excel_value)
        norm_db = normalize_equivalent(db_value)

    status = 'same' if norm_excel == norm_db else 'mismatch'
    error = f"Expected: {excel_value}" if status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Reference citation style',
        'Excel_value': excel_value,
        'DB_value': db_value,
        'Status': status,
        'Error': error
    })


# --- Table foootnote citation style ---
    excel_value = str(excel_row.get('Table footnote citation style (Numbered/Alphabet/Symbol etc.)', ''))
    db_value = str(db_row.get('tableFn.labelType', ''))

    norm_excel = normalize_equivalent(excel_value)
    norm_db = normalize_equivalent(db_value)


    status = 'same' if norm_excel == norm_db else 'mismatch'
    error = f"Expected: {excel_value}" if status == 'mismatch' else ''
    comparison_results.append({
        'Excel_key': 'Table footnote citation style',
        'Excel_value': excel_value,
        'DB_value': db_value,
        'Status': status,
        'Error': error
    })
# --- Figure citation style ---
    excel_value = str(excel_row.get('Figure citation style (Fig./Figure etc.)', ''))
    db_value = str(db_row.get('figure.label', ''))

    norm_excel = normalize_equivalent(excel_value)
    norm_db = normalize_equivalent(db_value)

    status = 'same' if norm_excel == norm_db else 'mismatch'
    error = f"Expected: {excel_value}" if status == 'mismatch' else ''

    comparison_results.append({
        'Excel_key': 'Figure citation style ',
        'Excel_value': excel_value,
        'DB_value': db_value,
        'Status': status,
        'Error': error
    })


    # Journal Cover Image
    excel_cover = normalize_value(excel_row['Journal cover image* (*Attach cover image)'])
    db_cover = normalize_value(db_row.get('coverImagePath', ''))

    cover_result = {
    'Excel_key': 'Journal cover image',
    'Excel_value': excel_cover,
    'DB_value': db_cover,
    'Status': '',
    'Error': '',
    'Image_URL': ''
    }

    if excel_cover == 'NA':
        cover_result['Status'] = 'info'
        cover_result['Error'] = 'Cover image not attached'
    elif excel_cover.upper() == 'ATTACHED':
            if db_cover:
             cover_result['Status'] = 'same'
             cover_result['Image_URL'] = f"https://pcv3-elsbook-live.s3.amazonaws.com/{db_cover}"
    else:
        cover_result['Status'] = ''
        cover_result['Error'] = 'Cover not attached in configuration ticket'

    comparison_results.append(cover_result)



 # --- Page Layout Style (actual or PDF-based logic) ---

    # Normalize helper
    def clean_text(value):
        """Trim, remove newlines, normalize spaces, and lowercase."""
        return re.sub(r'\s+', ' ', str(value).strip().replace('\n', ' ').replace('\r', ' ')).lower()

    # Mapping for known styles
    known_pdf_less_styles = {
        'a02-single-column',
        'a02-4c-single-column',
        'a03-single-column',
        'a08a-single-column',
        'p04-single-column (pdf less)',
        'a01-single-column (pdf less)'
    }

    known_pdf_styles = {'pdf', 'a11 (1 colour)'}

    # Try to match column name from Excel even if it's long
    possible_excel_keys = [
        'Page layout style (If PageCentral integration is applicable) (A02-Single-Column/A02-4c-Single-Column/A03-Single-Column and A08a-Single-Column)',
        'Page layout style'
    ]
    excel_key = next((key for key in possible_excel_keys if key in excel_row), None)

    if excel_key:
        excel_value_raw = excel_row.get(excel_key, '')
        excel_value = clean_text(excel_value_raw)

        # Determine expected DB value from Excel style
        if excel_value in known_pdf_less_styles:
            expected_db_value = 'pdf-less'
        elif excel_value in known_pdf_styles:
            expected_db_value = 'pdf'
        else:
            expected_db_value = excel_value  # fallback

        # Get DB value
        show_pdf_raw = clean_text(db_row.get('showAnnotatePdf', ''))
        if show_pdf_raw == 'true':
            db_value = 'pdf'
        elif show_pdf_raw == 'false':
            db_value = 'pdf-less'
        else:
            db_value = clean_text(db_row.get('pageLayoutStyle', ''))

        # Compare
        status = 'same' if db_value == expected_db_value else 'mismatch'
        error = f"Expected: {excel_value_raw}" if status == 'mismatch' else ''

        comparison_results.append({
            'Excel_key': 'Page layout style',
            'Excel_value': excel_value_raw,
            'DB_value': db_value,
            'Status': status,
            'Error': error
        })


    # PM name
    excel_PM = normalize_value(excel_row.get('New PM Internal/External', ''))
    db_PM_encrypted = db_row.get('projectManagerName', '')

    pm_status = ''
    pm_error = 'Decrypt the value and check PM name is correct and also Dashboard credential created'

    comparison_results.append({
                'Excel_key': 'New PM Internal/External',
                'Excel_value': excel_PM,
                'DB_value': db_PM_encrypted,   # Keep encrypted for debugging/logs
                'Status': pm_status,
                'Error': pm_error
            })

        
    try:
            excel_pf = normalize_value(excel_row.get('Proofing workflow', ''))
            # db_row['workflow_string'] is produced by fetch_data_from_sql_dump()
            db_pf = db_row.get('workflow_string', '') or ''

            status = 'same' if normalize_for_comparison(excel_pf) == normalize_for_comparison(db_pf) else 'mismatch'
            error = f"Expected: {excel_pf}" if status == 'mismatch' else ''

            comparison_results.append({
                'Excel_key': 'Proofing workflow',
                'Excel_value': excel_pf or '—',
                'DB_value': db_pf or '—',
                'Status': status,
                'Error': error
            })
    except Exception as e:
            comparison_results.append({
                'Excel_key': 'Proofing workflow',
                'Excel_value': normalize_value(excel_row.get('Proofing workflow', '')),
                'DB_value': '',
                'Status': 'error',
                'Error': f"Workflow extraction failed: {e}"
            })

    
    return comparison_results

# -- Workflow Extraction -- 

# def extract_proofing_workflow(sql_dump):
#  try:
#         excel_pf = normalize_value(excel_row.get('Proofing workflow', ''))
#         # db_row['workflow_string'] is produced by fetch_data_from_sql_dump()
#         db_pf = db_row.get('workflow_string', '') or ''

#         status = 'same' if normalize_for_comparison(excel_pf) == normalize_for_comparison(db_pf) else 'mismatch'
#         error = f"Expected: {excel_pf}" if status == 'mismatch' else ''

#         comparison_results.append({
#             'Excel_key': 'Proofing workflow',
#             'Excel_value': excel_pf or '—',
#             'DB_value': db_pf or '—',
#             'Status': status,
#             'Error': error
#         })
#  except Exception as e:
#         comparison_results.append({
#             'Excel_key': 'Proofing workflow',
#             'Excel_value': normalize_value(excel_row.get('Proofing workflow', '')),
#             'DB_value': '',
#             'Status': 'error',
#             'Error': f"Workflow extraction failed: {e}"
#         })




@app.route('/', methods=['GET', 'POST'])
def upload_and_compare():
    if request.method == 'POST':
        if 'excel_file' not in request.files or 'sql_dump_file' not in request.files:
            return "No file part in the request", 400

        excel_file = request.files['excel_file']
        sql_dump_file = request.files['sql_dump_file']

        if excel_file.filename == '' or sql_dump_file.filename == '':
            return "No file chosen", 400

        if excel_file and sql_dump_file:
            excel_file_path = os.path.join(app.config['UPLOAD_FOLDER'], excel_file.filename)
            sql_dump_file_path = os.path.join(app.config['UPLOAD_FOLDER'], sql_dump_file.filename)
            excel_file.save(excel_file_path)
            sql_dump_file.save(sql_dump_file_path)

            config_df = load_excel_config(excel_file_path)
            sql_dump = parse_sql_dump(sql_dump_file_path)

            excel_row = config_df.iloc[0]
            formatted_isbn = str(excel_row['Formatted ISBN'])
            db_row = fetch_data_from_sql_dump(formatted_isbn, sql_dump)

            if db_row:
                comparison_results = compare_values(excel_row, db_row)
                return render_template('results.html', results=comparison_results)
            else:
                return f"No matching data in SQL dump for Formatted ISBN: {formatted_isbn}", 400

    return render_template('upload.html')

if __name__ == '__main__':
    app.run(debug=True)
