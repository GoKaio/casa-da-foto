import argparse
import hashlib
import json
import logging
import math
import os
import re
import sys
import tempfile
import time
from contextlib import closing
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFont, ImageOps
from db import get_connection, lock_galeria
from facial_admin import preview_key
from supabase_client import PRIVATE_MARKER, is_supabase_configured, ler_imagem_supabase, upload_para_supabase_storage

MODELS = {
    'face_detection_yunet': ('face_detection_yunet_2023mar.onnx', '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'),
    'face_recognition_sface': ('face_recognition_sface_2021dec.onnx', '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'),
}
BYTE_LIMIT = 20 * 1024 * 1024


def model_paths(download=False):
    import requests

    folder = Path(os.getenv('FACE_MODEL_DIR') or ROOT / '.tmp' / 'modelos')
    result = []
    for family, (name, checksum) in MODELS.items():
        path = folder / name
        if download and not path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            url = f'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/{family}/{name}'
            with requests.get(url, timeout=(10, 120)) as response:
                response.raise_for_status()
                content = response.content
            if hashlib.sha256(content).hexdigest() != checksum:
                raise ValueError(f'Modelo inválido: {name}')
            path.write_bytes(content)
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f'Instale os modelos oficiais com --baixar-modelos ({name}).')
        result.append(str(path))
    return result


class Faces:
    def __init__(self):
        import cv2
        self.cv = cv2
        detector, recognizer = model_paths()
        self.detector = cv2.FaceDetectorYN.create(detector, '', (320, 320), 0.87)
        self.recognizer = cv2.FaceRecognizerSF.create(recognizer, '')

    def __call__(self, image):
        import numpy as np
        frame = self.cv.cvtColor(np.asarray(image), self.cv.COLOR_RGB2BGR)
        self.detector.setInputSize(image.size)
        _, faces = self.detector.detect(frame)
        vectors = []
        for face in faces if faces is not None else ():
            aligned = self.recognizer.alignCrop(frame, face)
            vector = self.recognizer.feature(aligned).flatten()
            norm = np.linalg.norm(vector)
            if norm > 0:
                vectors.append((vector / norm).tolist())
        return vectors


def read_photo(event, key, uploads):
    name = key.removeprefix(PRIVATE_MARKER).removeprefix('/uploads/').removeprefix('uploads/')
    if not re.fullmatch(rf'gal_{event}_[a-f0-9]{{32}}\.(?:jpg|jpeg|jfif|png|webp|gif)', name):
        raise ValueError('Original privado necessário')
    if key.startswith(PRIVATE_MARKER):
        content = ler_imagem_supabase(key, BYTE_LIMIT)
    elif not is_supabase_configured() and key.startswith(('/uploads/', 'uploads/')):
        with (uploads / name).open('rb') as handle:
            content = handle.read(BYTE_LIMIT+1)
    else:
        raise ValueError('Original privado necessário')
    if not 0 < len(content) <= BYTE_LIMIT:
        raise ValueError('Tamanho inválido')
    with Image.open(BytesIO(content)) as photo:
        if photo.width * photo.height > 80_000_000:
            raise ValueError('Tamanho inválido')
        photo.draft('RGB', (1920, 1920))
        image = ImageOps.exif_transpose(photo)
        image.thumbnail((1440, 1440))
        return image.convert('RGB')


def proof(image):
    size = max(10, min(32, min(image.size) // 14))
    font = ImageFont.load_default(size=size)
    stamp = Image.new('RGBA', (math.ceil(font.getlength('CASA DA FOTO')) + 10, size * 2))
    ImageDraw.Draw(stamp).text((5, size), 'CASA DA FOTO', font=font, anchor='lm',
                               fill=(255,255,255,150), stroke_width=1, stroke_fill=(25,18,14,110))
    stamp = stamp.rotate(28, expand=True, resample=Image.Resampling.BICUBIC)
    tile = Image.new('RGBA', image.size)
    for row, y in enumerate(range(-stamp.height//2, image.height, stamp.height + size)):
        for x in range(-stamp.width//2 if row % 2 else 0, image.width, stamp.width + size):
            tile.paste(stamp, (x,y))
    output = BytesIO()
    marked = Image.alpha_composite(image.convert('RGBA'), tile).convert('RGB')
    marked.info.clear()
    marked.save(output, 'JPEG', quality=77, optimize=True)
    return output.getvalue()


def save_groups(conn, event, photo, vectors):
    rows = conn.execute('SELECT id,embedding FROM venda_pessoas WHERE evento_id=? ORDER BY id', (event,)).fetchall()
    known = {r['id']:json.loads(r['embedding']) for r in rows if r['embedding']}
    used = set()
    count = len(rows)
    for vector in vectors:
        candidates = [(sum(a*b for a,b in zip(vector, ref)), person) for person,ref in known.items() if person not in used]
        score, person = max(candidates, default=(-1, None))
        if score < 0.45:
            count += 1
            person = conn.execute('INSERT INTO venda_pessoas (evento_id,nome,embedding) VALUES (?,?,?)',
                                  (event,f'Pessoa {count}',json.dumps(vector))).lastrowid
        used.add(person)
        conn.execute('INSERT INTO venda_grupos (evento_id,foto_id,pessoa_id) VALUES (?,?,?)', (event,photo,person))


def process(event, faces, uploads):
    while True:
        with closing(get_connection()) as conn:
            lock_galeria(conn)
            task = conn.execute("""SELECT f.id,f.arquivo FROM fotos f JOIN venda_eventos e ON e.id=f.galeria_id
                LEFT JOIN venda_previas v ON v.id=f.id WHERE e.id=? AND e.processar=1 AND v.id IS NULL
                ORDER BY f.id LIMIT 1""", (event,)).fetchone()
            if not task:
                conn.execute('UPDATE venda_eventos SET processar=0 WHERE id=?', (event,))
                conn.commit()
                return
        photo = task['id']
        try:
            image = read_photo(event, task['arquivo'], uploads)
        except (OSError, ValueError, Image.DecompressionBombError):
            vectors, state = [], 'erro'
            logging.warning('Evento %d, foto %d: original inválido ou indisponível', event, photo)
        else:
            vectors, state = faces(image), 'pronta'
            content = proof(image)
            key = preview_key(event, photo)
            if is_supabase_configured():
                upload_para_supabase_storage(content,key,'image/jpeg',private=True,overwrite=True)
            else:
                target = uploads / key
                target.parent.mkdir(parents=True,exist_ok=True)
                with tempfile.NamedTemporaryFile(delete=False, dir=target.parent) as temp:
                    temp.write(content)
                os.replace(temp.name, target)
        with closing(get_connection()) as conn:
            lock_galeria(conn)
            valid = conn.execute("""SELECT f.id FROM fotos f JOIN venda_eventos e ON e.id=f.galeria_id
                LEFT JOIN venda_previas v ON v.id=f.id WHERE e.processar=1 AND e.id=? AND f.id=? AND v.id IS NULL""",
                                 (event,photo)).fetchone()
            if valid:
                conn.execute('INSERT INTO venda_previas (id,evento_id,estado) VALUES (?,?,?)', (photo,event,state))
                save_groups(conn,event,photo,vectors)
                conn.commit()


def main():
    parser = argparse.ArgumentParser(description='Prepara apenas eventos enfileirados pelo estúdio.')
    parser.add_argument('--baixar-modelos', action='store_true')
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--galeria', type=int)
    args = parser.parse_args()
    if args.baixar_modelos:
        model_paths(download=True)
        return
    faces = Faces()
    uploads = Path(os.getenv('UPLOAD_DIR') or ROOT / 'uploads')
    while True:
        try:
            with closing(get_connection()) as conn:
                events = conn.execute('SELECT id FROM venda_eventos WHERE processar=1 ORDER BY id').fetchall()
            for event in events:
                if args.galeria is None or args.galeria == event['id']:
                    try:
                        process(event['id'], faces, uploads)
                    except Exception:
                        if not args.watch:
                            raise
                        logging.exception('Falha ao preparar evento %d. Ele continua na fila.', event['id'])
        except Exception:
            if not args.watch:
                raise
            logging.exception('Falha de processamento. A fila será consultada novamente.')
        if not args.watch:
            return
        time.sleep(30)


if __name__ == '__main__':
    main()
