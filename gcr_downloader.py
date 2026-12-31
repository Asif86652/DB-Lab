import io
import re
from pathlib import Path
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

BASE_DIR = Path(__file__).resolve().parent
TOKEN_PATH = BASE_DIR / 'token.json'
CREDENTIALS_PATH = BASE_DIR / 'credentials.json'
OUTPUT_FOLDER = BASE_DIR / 'GCR_Lab_Tasks'
SCOPES = ['https://www.googleapis.com/auth/' + scope for scope in (
    'classroom.courses.readonly', 'classroom.student-submissions.me.readonly',
    'classroom.courseworkmaterials.readonly', 'classroom.announcements.readonly',
    'drive.readonly')]
CATEGORIES = ['Assignments', 'Labs', 'Sessionals', 'Quizzes', 'Lectures', 'Other Documents']


def authenticate():
    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES) if TOKEN_PATH.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
            creds = flow.run_local_server(host='localhost', port=8080, timeout_seconds=120, prompt='consent')
        TOKEN_PATH.write_text(creds.to_json(), encoding='utf-8')
    print('Authentication successful!')
    return creds


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(name)).strip('. ')[:90].rstrip('. ')
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', name, re.I):
        name = '_' + name
    return name or 'Untitled'


def get_all_pages(method, key, **kwargs):
    results, token = [], None
    while True:
        response = method(pageToken=token, **kwargs).execute(num_retries=3)
        results.extend(response.get(key, []))
        token = response.get('nextPageToken')
        if not token:
            return results


def parse_selection(value, total):
    value = value.strip().lower()
    if value == 'all':
        return list(range(total))
    if value in ('skip', 'none', '0'):
        return []
    selected = set()
    for part in value.split(','):
        match = re.fullmatch(r'\s*(\d+)\s*(?:-\s*(\d+)\s*)?', part)
        if not match:
            raise ValueError('Use all, 1,3, or 1-5,8.')
        start = int(match[1]); end = int(match[2] or match[1])
        if not 1 <= start <= end <= total:
            raise ValueError(f'Choose numbers between 1 and {total}.')
        selected.update(range(start - 1, end))
    return sorted(selected)


def ask_selection(prompt, total):
    while True:
        try:
            return parse_selection(input(prompt), total)
        except ValueError as error:
            print(error)


def title(post):
    return (post.get('title') or post.get('text', '')[:80] or 'Untitled').replace('\n', ' ')


def natural_key(value):
    return [(0, int(p)) if p.isdigit() else (1, p.lower()) for p in re.split(r'(\d+)', value)]


def attachments(post):
    return [m['driveFile']['driveFile'] for m in post.get('materials', []) if m.get('driveFile', {}).get('driveFile', {}).get('id')]


def classify(post, course):
    # Prefer the post title and attachment names over the course name.
    patterns = [
        ('Sessionals', r'\b(?:sessionals?|mid[\s_-]?terms?|mid[\s_-]?[12]|exams?|examinations?|s[12])\b'),
        ('Quizzes', r'\b(?:quiz(?:zes)?)(?=\b|\d)'),
        ('Labs', r'\b(?:labs?|laboratory|practicals?|experiments?)(?=\b|\d)'),
        ('Assignments', r'\b(?:assignments?|homework|assign)(?=\b|\d)'),
        ('Lectures', r'\b(?:lectures?|slides?|weeks?|chapters?|notes|handouts?)(?=\b|\d)')]
    for text in (title(post), ' '.join(a.get('title', '') for a in attachments(post))):
        for category, pattern in patterns:
            if re.search(pattern, text.replace('_', ' '), re.I):
                return category
    if post.get('workType') == 'ASSIGNMENT':
        return 'Labs' if 'lab' in course['name'].lower() else 'Assignments'
    return 'Other Documents'


def fetch_posts(classroom, course):
    posts = []
    resource = classroom.courses()
    sources = [('Coursework', resource.courseWork().list, 'courseWork'),
               ('Materials', resource.courseWorkMaterials().list, 'courseWorkMaterial'),
               ('Announcements', resource.announcements().list, 'announcements')]
    for source, method, key in sources:
        try:
            items = get_all_pages(method, key, courseId=course['id'])
            for post in items:
                if attachments(post):
                    post['_source'] = source
                    post['_category'] = classify(post, course)
                    posts.append(post)
            print(f'{source}: {len(items)} posts scanned')
        except Exception as error:
            print(f'Could not fetch {source}: {error}')
    return sorted(posts, key=lambda p: natural_key(title(p)))


def select_posts(classroom, course):
    print(f'\nScanning {course["name"]}...')
    posts = fetch_posts(classroom, course)
    if not posts:
        print('No posts with downloadable attachments found.')
        return []
    groups = {c: [p for p in posts if p['_category'] == c] for c in CATEGORIES}
    for i, category in enumerate(CATEGORIES, 1):
        print(f'{i}. {category} ({len(groups[category])})')
    print(f'7. Everything ({len(posts)})\n0. Skip classroom')
    choices = ask_selection('Select categories: ', 7)
    lists = [('Everything', posts)] if 6 in choices else [(CATEGORIES[i], groups[CATEGORIES[i]]) for i in choices]
    selected = []
    for category, items in lists:
        if not items:
            continue
        print(f'\nAvailable {category}:')
        for i, post in enumerate(items, 1):
            print(f'{i:3}. {title(post)} [{len(attachments(post))} files]')
        indices = ask_selection('Select tasks (all, 1-5, 1,3,7, skip): ', len(items))
        selected.extend((course, items[i]) for i in indices)
    return selected


EXPORT_TYPES = {
    'application/vnd.google-apps.document': ('application/pdf', '.pdf'),
    'application/vnd.google-apps.presentation': ('application/pdf', '.pdf'),
    'application/vnd.google-apps.spreadsheet': ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.xlsx'),
    'application/vnd.google-apps.drawing': ('application/pdf', '.pdf')}


def download_file(drive, file_id, folder):
    meta = drive.files().get(fileId=file_id, fields='name,mimeType', supportsAllDrives=True).execute(num_retries=3)
    name, mime = safe_name(meta['name']), meta['mimeType']
    if mime in EXPORT_TYPES:
        export_mime, extension = EXPORT_TYPES[mime]
        if not name.lower().endswith(extension):
            name += extension
        request = drive.files().export_media(fileId=file_id, mimeType=export_mime)
    elif mime.startswith('application/vnd.google-apps.'):
        raise ValueError(f'Unsupported Google file type: {mime}')
    else:
        request = drive.files().get_media(fileId=file_id, supportsAllDrives=True)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    if path.is_file():
        print(f'    Already exists: {name}')
        return 'skipped'
    temp = path.with_name(path.name + '.part')
    print(f'    Downloading: {name}')
    try:
        with io.FileIO(temp, 'wb') as stream:
            downloader = MediaIoBaseDownload(stream, request)
            done = False
            while not done:
                status, done = downloader.next_chunk(num_retries=3)
                if status:
                    print(f'\r    Progress: {status.progress():.0%}', end='', flush=True)
        temp.replace(path)
        print(f'\n    Saved: {name}')
        return 'downloaded'
    finally:
        temp.unlink(missing_ok=True)


def main():
    creds = authenticate()
    classroom = build('classroom', 'v1', credentials=creds, cache_discovery=False)
    drive = build('drive', 'v3', credentials=creds, cache_discovery=False)
    print('Fetching classrooms...')
    courses = sorted(get_all_pages(classroom.courses().list, 'courses', courseStates=['ACTIVE', 'ARCHIVED']), key=lambda c: natural_key(c['name']))
    if not courses:
        print('No classrooms found.')
        return
    for i, course in enumerate(courses, 1):
        print(f'{i:3}. {course["name"]} [{course.get("courseState", "")}]')
    while True:
        choice = input('Select classrooms (all, lab, 1-5, 1,3): ').strip().lower()
        try:
            selected = [c for c in courses if 'lab' in c['name'].lower()] if choice == 'lab' else [courses[i] for i in parse_selection(choice, len(courses))]
            break
        except ValueError as error:
            print(error)
    queue = []
    for course in selected:
        queue.extend(select_posts(classroom, course))
    if not queue:
        print('Nothing selected.')
        return
    print('\nDOWNLOAD PLAN')
    for course, post in queue:
        print(f'[{course["name"]}] [{post["_category"]}] {title(post)}')
    print(f'Posts: {len(queue)} | File attachments: {sum(len(attachments(p)) for _, p in queue)}')
    if input('Proceed with download? (y/n): ').strip().lower() not in ('y', 'yes'):
        return
    counts = {'downloaded': 0, 'skipped': 0, 'errors': 0}
    for course, post in queue:
        folder = OUTPUT_FOLDER / safe_name(course['name']) / post['_category'] / safe_name(title(post))
        print(f'\nProcessing: {title(post)}')
        for attachment in attachments(post):
            try:
                result = download_file(drive, attachment['id'], folder)
                counts[result] += 1
            except Exception as error:
                counts['errors'] += 1
                print(f'    Download failed: {error}')
    print('\nDOWNLOAD SUMMARY')
    for key, value in counts.items():
        print(f'{key.capitalize()}: {value}')
    print(f'Output: {OUTPUT_FOLDER}')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\nCancelled.')
