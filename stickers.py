"""Stickers con sonido dentro de TALOS (lo mismo que hace lajt-sticker-bot, sin abrir otra ventana).

Alguien manda ".soundsticker" (como descripcion de un video/GIF/foto, o respondiendo a uno):
  video / GIF            -> sticker animado (con sonido si el video tiene)
  foto en movimiento     -> usa su video
  foto                   -> sticker fijo
  sticker                -> lo reenvia
Reacciona ⏳ mientras trabaja, ✅ cuando sale y ❌ si falla; si falla, responde explicando por que.

Basado en lajt-sticker-bot (LAJT-A) / whatsapp-sound-sticker (raditted).
"""
import base64
import glob
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time

COMMAND = ".soundsticker"
PACK = "Sound Sticker"
AUTHOR = "TALOS"
PACK_ID = "com.whatsapp.soundsticker"
MAX_VIDEO_SECONDS = 10
MAX_AUDIO_SECONDS = 9.9
MAX_WEBP_BYTES = 1_000_000
WEBP_LADDER = [(512, 60, 15), (384, 60, 15), (320, 60, 15), (384, 45, 12), (320, 45, 12), (256, 45, 10),
               (320, 30, 10), (256, 30, 8), (256, 20, 8)]
MOTION_PHOTO = 12

state = {"folder": None, "log": print, "client": None}
jobs = queue.Queue()
motion = {"videos": {}, "alias": {}}      # id de la foto -> video (bytes serializados); id copia -> id foto
motion_lock = threading.Lock()


# ---------------------------------------------------------------- arranque

def start(folder, log=print):
    state["folder"], state["log"] = folder, log
    try:
        with open(os.path.join(folder, "motion-photos.json"), encoding="utf-8") as f:
            saved = json.load(f)
        motion["videos"] = saved.get("videos", {})
        motion["alias"] = saved.get("alias", {})
    except Exception:
        pass
    threading.Thread(target=_worker, daemon=True, name="stickers").start()


def _save_motion():
    try:
        with open(os.path.join(state["folder"], "motion-photos.json"), "w", encoding="utf-8") as f:
            json.dump(motion, f)
    except Exception:
        pass


# ---------------------------------------------------------------- mensajes que llegan

def handle(client, ev, old=False):
    """Se llama con CADA mensaje. Guarda los videos de fotos en movimiento y, si es el comando,
    lo pone en cola. Devuelve True si el mensaje era el comando (para que nadie mas lo responda)."""
    state["client"] = client
    msg = ev.Message
    _remember_motion(ev)
    if _pick(msg)[0] is not None:  # lo ultimo que mando cada quien (por si piden el sticker despues)
        src = ev.Info.MessageSource
        last_media[(str(src.Chat), str(src.Sender))] = (time.time(), ev)
    text = (msg.conversation or msg.extendedTextMessage.text or msg.imageMessage.caption
            or msg.videoMessage.caption or "").strip().lower()
    if text != COMMAND:
        return False
    if not old:
        jobs.put(ev)
    return True


def _remember_motion(ev):
    msg = ev.Message
    for m in (msg, msg.associatedChildMessage.message if msg.HasField("associatedChildMessage") else None):
        if m is None:
            continue
        assoc = m.messageContextInfo.messageAssociation if m.HasField("messageContextInfo") else None
        if assoc is None or not assoc.HasField("parentMessageKey"):
            assoc = msg.messageContextInfo.messageAssociation if msg.HasField("messageContextInfo") else None
        parent = assoc.parentMessageKey.ID if assoc is not None and assoc.HasField("parentMessageKey") else ""
        if not parent:
            continue
        with motion_lock:
            if ev.Info.ID and ev.Info.ID != parent:
                motion["alias"][ev.Info.ID] = parent
            if m.HasField("videoMessage") and (assoc.associationType == MOTION_PHOTO
                                                or m.videoMessage.HasField("motionPhotoPresentationOffsetMS")):
                motion["videos"][parent] = base64.b64encode(m.videoMessage.SerializeToString()).decode()
                while len(motion["videos"]) > 2000:
                    motion["videos"].pop(next(iter(motion["videos"])))
                state["log"](f"   🎞️ video de foto en movimiento guardado")
        threading.Timer(2, _save_motion).start()


def _find_motion(photo_id, image):
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import VideoMessage
    with motion_lock:
        ids = {photo_id}
        for _ in range(3):
            for x in list(ids):
                if x in motion["alias"]:
                    ids.add(motion["alias"][x])
                ids.update(c for c, p in motion["alias"].items() if p == x)
        for x in ids:
            if x and x in motion["videos"]:
                return VideoMessage.FromString(base64.b64decode(motion["videos"][x]))
        ts = image.mediaKeyTimestamp if image is not None else 0
        best = None
        if ts:
            for data in motion["videos"].values():
                video = VideoMessage.FromString(base64.b64decode(data))
                diff = abs(video.mediaKeyTimestamp - ts)
                if diff <= 30 and (best is None or diff < best[0]):
                    best = (diff, video)
        return best[1] if best else None


# ---------------------------------------------------------------- trabajo

last_media = {}  # (chat, quien) -> (cuando, mensaje con foto/video/sticker)


def request(ev):
    """Pedido desde TALOS ("hazme este video sticker"): igual que ".soundsticker"."""
    jobs.put(ev)


class Problem(Exception):
    """Un fallo con explicacion para la persona."""


def _worker():
    while True:
        ev = jobs.get()
        try:
            _make(ev)
        except Exception as e:  # nunca se cae el hilo
            state["log"](f"   ❌ sticker: {e}")


def _pick(msg):
    if msg.HasField("videoMessage"):
        return msg.videoMessage, "video"
    if msg.HasField("imageMessage"):
        return msg.imageMessage, "image"
    if msg.HasField("stickerMessage"):
        return msg.stickerMessage, "sticker"
    return None, None


def _make(ev):
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
    client = state["client"]
    chat = ev.Info.MessageSource.Chat
    msg = ev.Message
    react(ev, "⏳")
    tmp = tempfile.mkdtemp(prefix="sticker_")
    try:
        media, kind = _pick(msg)
        photo_id = ev.Info.ID if kind == "image" else None
        if kind is None or kind == "sticker":
            ctx = (msg.extendedTextMessage.contextInfo if msg.HasField("extendedTextMessage")
                   else msg.imageMessage.contextInfo if msg.HasField("imageMessage")
                   else msg.videoMessage.contextInfo)
            recent = last_media.get((str(chat), str(ev.Info.MessageSource.Sender)))
            if not ctx.HasField("quotedMessage") and recent and time.time() - recent[0] < 180:
                ev_media = recent[1]  # no respondio a nada: uso lo ultimo que mando esa persona
                media, kind = _pick(ev_media.Message)
                photo_id = ev_media.Info.ID if kind == "image" else None
            elif not ctx.HasField("quotedMessage"):
                raise Problem("No veo ningún video, GIF, foto o sticker. Manda .soundsticker como descripción "
                              "del video, o respondiendo a uno.")
            else:
                media, kind = _pick(ctx.quotedMessage)
                if kind is None:
                    raise Problem("Ese mensaje no es un video, GIF, foto ni sticker, así que no puedo hacer sticker.")
                photo_id = ctx.stanzaID if kind == "image" else None
        if kind == "image" and photo_id:  # foto en movimiento: usar su video
            for _ in range(20):
                video = _find_motion(photo_id, media)
                if video is not None or ev.Info.ID != photo_id:
                    break
                time.sleep(0.3)
            if video is not None:
                media, kind = video, "video"
                state["log"]("   🎞️ es foto en movimiento: uso su video")
        try:
            wrapper = Message(**{f"{kind}Message": media})
            data = client.download_any(wrapper)
        except Exception as e:
            raise Problem("No pude descargar el archivo de WhatsApp. Puede que sea muy viejo (WhatsApp lo "
                          f"borra de sus servidores) o que se haya mandado como 'ver una vez'. ({e})")
        if not data:
            raise Problem("WhatsApp me dio el archivo vacío. Intenta reenviarlo.")
        if kind == "sticker":
            client.send_sticker(chat, data, passthrough=True)
            react(ev, "✅")
            state["log"]("   🎭 sticker reenviado")
            return
        if kind == "image":
            mp4 = _embedded_mp4(data)
            if mp4:
                data, kind = mp4, "video"
                state["log"]("   🎞️ foto en movimiento (video dentro del JPG)")
        ffmpeg, ffprobe = _ffmpeg()
        src = os.path.join(tmp, "in." + ("mp4" if kind == "video" else "jpg"))
        with open(src, "wb") as f:
            f.write(data)
        has_audio = kind == "video" and _has_audio(ffprobe, src)
        webp, size = _to_webp(ffmpeg, src, os.path.join(tmp, "out.webp"), animated=kind == "video")
        audio = _to_opus(ffmpeg, src, os.path.join(tmp, "out.ogg")) if has_audio else None
        seconds = _duration(ffprobe, os.path.join(tmp, "out.ogg")) if audio else 0
        _send(client, chat, webp, size, kind == "video", audio, seconds)
        react(ev, "✅")
        state["log"]("   🎭 sticker " + ("con sonido" if audio else "animado" if kind == "video" else "fijo")
                     + " enviado")
    except Problem as p:
        _fail(ev, str(p))
    except Exception as e:
        _fail(ev, f"Algo salió mal haciendo el sticker: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _fail(ev, reason):
    react(ev, "❌")
    state["log"](f"   ❌ sticker: {reason}")
    try:
        state["client"].reply_message(f"❌ No pude hacer el sticker. {reason}", ev)
    except Exception:
        pass


def react(ev, emoji):
    try:
        client = state["client"]
        src = ev.Info.MessageSource
        client.send_message(src.Chat, client.build_reaction(src.Chat, src.Sender, ev.Info.ID, emoji))
    except Exception:
        pass


# ---------------------------------------------------------------- conversion (FFmpeg)

def _ffmpeg():
    found = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if all(found):
        return found
    for base in glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\*\bin")) + \
            [os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links"), r"C:\ffmpeg\bin",
             r"C:\Program Files\ffmpeg\bin"]:
        a, b = os.path.join(base, "ffmpeg.exe"), os.path.join(base, "ffprobe.exe")
        if os.path.exists(a) and os.path.exists(b):
            return a, b
    raise Problem("No encontré FFmpeg en tu PC, y lo necesito para convertir. Instálalo con: "
                  "winget install Gyan.FFmpeg (y luego cierra y abre TALOS).")


def _run(args):
    flags = 0x08000000 if os.name == "nt" else 0  # sin ventanas negras
    done = subprocess.run(args, capture_output=True, text=True, timeout=180, creationflags=flags)
    if done.returncode != 0:
        detail = (done.stderr or "").strip().splitlines()
        raise RuntimeError("FFmpeg falló: " + (detail[-1] if detail else "sin detalle"))
    return done.stdout


def _duration(ffprobe, path):
    try:
        out = json.loads(_run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", path]))
        return float(out["format"]["duration"])
    except Exception:
        return MAX_AUDIO_SECONDS


def _has_audio(ffprobe, path):
    out = json.loads(_run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type", "-of", "json", path]))
    return any(s.get("codec_type") == "audio" for s in out.get("streams", []))


def _to_webp(ffmpeg, src, out, animated):
    for size, quality, fps in WEBP_LADDER:
        vf = f"scale={size}:{size}:force_original_aspect_ratio=increase,crop={size}:{size}"
        args = [ffmpeg, "-y", "-v", "error", "-i", src]
        if animated:
            args += ["-t", str(MAX_VIDEO_SECONDS), "-vf", f"fps={fps}," + vf, "-loop", "0", "-c:v", "libwebp_anim"]
        else:
            args += ["-vf", vf, "-frames:v", "1", "-c:v", "libwebp"]
        _run(args + ["-lossless", "0", "-q:v", str(quality), "-an", out])
        with open(out, "rb") as f:
            webp = _inject_exif(f.read(), size)
        if len(webp) <= MAX_WEBP_BYTES:
            return webp, size
    raise Problem("El video es muy pesado para sticker incluso en la calidad más baja. Prueba con uno más corto.")


def _to_opus(ffmpeg, src, out):
    step = out + ".1.ogg"
    _run([ffmpeg, "-y", "-v", "error", "-i", src, "-vn", "-t", str(MAX_AUDIO_SECONDS), "-c:a", "libopus",
          "-b:a", "64k", step])
    _run([ffmpeg, "-y", "-v", "error", "-i", step, "-ac", "1", "-c:a", "libopus", "-b:a", "32k", out])
    with open(out, "rb") as f:
        return f.read()


def _embedded_mp4(data):
    """Fotos en movimiento de Android: el MP4 va pegado al final del JPG."""
    i = data.find(b"ftyp", 4)
    while i != -1:
        start = i - 4
        if start > 0 and 8 <= struct.unpack(">I", data[start:i])[0] < 256:
            return data[start:]
        i = data.find(b"ftyp", i + 4)
    return None


def _inject_exif(webp, size):
    """Le pone al WebP los datos del paquete de stickers (nombre y autor)."""
    meta = json.dumps({"sticker-pack-id": PACK_ID, "sticker-pack-name": PACK, "sticker-pack-publisher": AUTHOR,
                       "emojis": [""]}).encode()
    exif = bytes([0x49, 0x49, 0x2A, 0, 8, 0, 0, 0, 1, 0, 0x41, 0x57, 7, 0, 0, 0, 0, 0, 0x16, 0, 0, 0])
    exif = exif[:14] + struct.pack("<I", len(meta)) + exif[18:] + meta

    def chunk(cc, payload):
        return cc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) % 2 else b"")

    if webp[:4] != b"RIFF" or webp[8:12] != b"WEBP":
        return webp
    chunks, has_vp8x, alpha, anim, pos = [], False, False, False, 12
    while pos + 8 <= len(webp):
        cc, n = webp[pos:pos + 4], struct.unpack("<I", webp[pos + 4:pos + 8])[0]
        payload = bytearray(webp[pos + 8:pos + 8 + n])
        if cc != b"EXIF":
            if cc == b"VP8X":
                payload[0] |= 0x08
                has_vp8x = True
            alpha |= cc == b"ALPH"
            anim |= cc == b"ANIM"
            chunks.append(chunk(cc, bytes(payload)))
        pos += 8 + n + (n % 2)
    if not has_vp8x:
        flags = 0x08 | (0x10 if alpha else 0) | (0x02 if anim else 0)
        vp8x = bytes([flags, 0, 0, 0]) + (size - 1).to_bytes(3, "little") + (size - 1).to_bytes(3, "little")
        chunks.insert(0, chunk(b"VP8X", vp8x))
    chunks.append(chunk(b"EXIF", exif))
    body = b"".join(chunks)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


# ---------------------------------------------------------------- envio

def _send(client, chat, webp, size, animated, audio, seconds=0):
    from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import AudioMessage, FutureProofMessage, Message, StickerMessage
    from neonize.utils.enum import MediaType
    try:
        up = client.upload(webp, MediaType.MediaImage)
    except Exception as e:
        raise Problem(f"WhatsApp no me dejó subir el sticker. Revisa el internet de la PC. ({e})")
    sticker = StickerMessage(URL=up.url, directPath=up.DirectPath, fileEncSHA256=up.FileEncSHA256,
                             fileLength=up.FileLength, fileSHA256=up.FileSHA256, mediaKey=up.MediaKey,
                             mimetype="image/webp", isAnimated=animated, width=size, height=size)
    if not audio:
        client.send_message(chat, Message(stickerMessage=sticker))
        return
    try:
        au = client.upload(audio, MediaType.MediaAudio)
    except Exception as e:
        raise Problem(f"WhatsApp no me dejó subir el sonido del sticker. ({e})")
    seconds = max(1, round(min(MAX_AUDIO_SECONDS, seconds or MAX_AUDIO_SECONDS)))
    voice = AudioMessage(URL=au.url, directPath=au.DirectPath, fileEncSHA256=au.FileEncSHA256,
                         fileLength=au.FileLength, fileSHA256=au.FileSHA256, mediaKey=au.MediaKey,
                         mimetype="audio/ogg; codecs=opus", seconds=seconds, PTT=False)
    # El sticker con sonido: Message.audioStickerMessage -> FutureProofMessage.message -> stickerMessage
    # (con su audioMessage adentro), igual que lo arma WhatsApp.
    sticker.audioMessage.CopyFrom(voice)
    client.send_message(chat, Message(audioStickerMessage=FutureProofMessage(
        message=Message(stickerMessage=sticker))))
