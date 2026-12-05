import base64
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import cv2
import imageio_ffmpeg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
DATA_DIR = os.path.join(BASE_DIR, "data")
TEMP_DIR = os.path.join(BASE_DIR, "temp")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)

YOUTUBE_HUMOR_QUERIES = [
    "afonso padilha stand up corte",
    "bruna louise stand up corte",
    "thiago ventura stand up corte",
    "igor guimarães stand up corte",
    "porta dos fundos trecho",
    "podpah corte oficial engraçado",
    "ticaracaticast corte oficial",
    "achismos mauricio meirelles corte",
    "diogo defante entrevista rua",
    "inteligencia ltda corte engraçado",
]

TIKTOK_HUMOR_QUERIES = [
    "podpah corte engracado",
    "ticaracaticast corte engracado",
    "afonso padilha stand up",
    "bruna louise stand up",
    "thiago ventura stand up",
    "diogo defante entrevista engracada",
    "porta dos fundos humor",
    "rafael portugal humor",
    "igor guimaraes podcast engracado",
    "achismos mauricio meirelles corte",
    "casimiro reagindo engracado",
    "fabio porchat historia engracada",
    "whindersson nunes stand up",
    "rodrigo marques stand up",
    "matheus ceara piada",
    "danilo gentili entrevista engracada",
    "cortes podcast engracados brasil",
    "entrevista de rua engracada brasil",
]

TWITCH_BR_CREATORS = [
    "alanzoka", "cellbit", "tioorochitwitch", "mount", "gaules",
    "calango", "felps", "smzinho", "baiano", "yoda",
    "bisteconee", "hayashii", "minerva", "deercheerup",
]

BLOCKED_WORDS = [
    "crime", "morte", "morreu", "execu", "assassin", "tiro", "bala", "acidente",
    "tragedia", "tragédia", "sangue", "policia", "polícia", "preso", "facção",
    "kill", "dead", "death", "murder", "shooting", "gun", "crash", "accident",
    "fight", "briga", "war", "guerra", "nsfw", "blood", "luto", "morre ",
    "tigrinho", "blaze", "cassino", "aposta", "betano", "bet365", "fortune tiger",
    " +18", "18+", "nude", "pelad", "sexo", "onlyfans", "privacy", "suicid",
    "top 5", "top 10", "top 3", "ranking", "rank ", "ranks",
]


def _get_secret(env_name, filename):
    v = (os.environ.get(env_name) or "").strip()
    if v:
        return v
    p = os.path.join(ROOT_DIR, "_render_secrets", filename)
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"used_ids": [], "posts": []}


def save_history(video_id, metadata=None):
    hist = load_history()
    used = hist.setdefault("used_ids", [])
    if video_id not in used:
        used.append(video_id)
    if metadata:
        hist.setdefault("posts", []).append(metadata)
        hist["posts"] = hist["posts"][-120:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, indent=2, ensure_ascii=False)


def get_recent_published_titles(limit=40):
    hist = load_history()
    posts = hist.get("posts") or []
    titles = []
    for p in reversed(posts):
        t = (p.get("yt_title") or p.get("original_title") or "").strip()
        if t and t not in titles:
            titles.append(t)
        if len(titles) >= limit:
            break
    return titles


def _is_blocked(title):
    t = f" {(title or '').lower()} "
    return any(w in t for w in BLOCKED_WORDS)


def _parse_iso_duration(iso_dur):
    if not iso_dur or not iso_dur.startswith("PT"):
        return 0
    total, num = 0, ""
    for ch in iso_dur[2:]:
        if ch.isdigit():
            num += ch
        else:
            val = int(num or 0)
            num = ""
            if ch == "H":
                total += val * 3600
            elif ch == "M":
                total += val * 60
            elif ch == "S":
                total += val
    return total


def _fetch_videos_metadata_api(video_ids):
    """Busca metadados oficiais de até 50 vídeos via YouTube Data API v3 com rotação OAuth (1 -> 2 -> 3)."""
    token = None
    try:
        from uploader import get_youtube_access_token  # noqa: WPS433
        for idx in (1, 2, 3):
            try:
                token = get_youtube_access_token(idx)
                if token:
                    break
            except Exception:
                pass
    except Exception:
        pass
    if not token:
        return {}

    result = {}
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        url = f"https://www.googleapis.com/youtube/v3/videos?part=snippet,contentDetails,statistics&id={urllib.parse.quote(','.join(chunk))}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for item in data.get("items", []):
            vid = item["id"]
            sn = item.get("snippet", {})
            cd = item.get("contentDetails", {})
            st = item.get("statistics", {})
            pub_iso = sn.get("publishedAt", "")
            ts = datetime.fromisoformat(pub_iso.replace("Z", "+00:00")).timestamp() if pub_iso else None
            result[vid] = {
                "id": vid,
                "title": sn.get("title", ""),
                "description": sn.get("description", ""),
                "language": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "",
                "duration": _parse_iso_duration(cd.get("duration", "")),
                "view_count": int(st.get("view_count") or st.get("viewCount") or 0),
                "timestamp": ts,
                "webpage_url": f"https://www.youtube.com/watch?v={vid}",
            }
    return result


def _ensure_h264_mp4(path, max_dur=27.0):
    """Garante vídeo H.264 + áudio AAC limpo (11s-27s) compatível com OpenCV e FFmpeg."""
    cap = cv2.VideoCapture(path)
    ok, _ = cap.read()
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    n_frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    cap.release()
    dur = (n_frames / fps) if (fps > 0 and n_frames > 0) else 0
    if ok and 8.0 <= dur <= max_dur + 1.0:
        return
    tmp = path + ".h264.mp4"
    cmd = [FFMPEG_EXE, "-y", "-i", path]
    if dur > max_dur + 1.0:
        cmd += ["-t", f"{max_dur:.2f}"]
    cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", "-ac", "2", tmp]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=75)
    os.replace(tmp, path)


def _validate_humor_clip_gemini(video_path, source_label, raw_title="", min_score=7):
    """
    GATE DE ALTA RESOLUÇÃO V10 (ÁUDIO REAL + 4 FRAMES 640px NO GEMINI):
    - Reprova IMEDIATAMENTE qualquer conteúdo +18, sensual/biquíni apelativo, violência, sangue, tragédia, aposta/tigrinho/slot!
    - Exige nota >= min_score (7 ou 8), áudio compreensível em PT-BR e cena com humor/curiosidade real!
    """
    from producao.gemini_client import gemini_text  # noqa: WPS433

    cap = cv2.VideoCapture(video_path)
    tot = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    dur = tot / fps if (tot > 0 and fps > 0) else 0.0
    if dur < 9.0:
        cap.release()
        return False, {"motivo": f"curto demais ({dur:.1f}s)"}

    frames_b64 = []
    for frac in (0.12, 0.38, 0.65, 0.88):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(tot * frac))
        ok, fr = cap.read()
        if ok and fr is not None:
            h, w = fr.shape[:2]
            sc = 640.0 / max(h, w)
            if sc < 1.0:
                fr = cv2.resize(fr, (int(w * sc), int(h * sc)), interpolation=cv2.INTER_AREA)
            ok_e, buf = cv2.imencode(".jpg", fr, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
            if ok_e:
                frames_b64.append(base64.b64encode(buf.tobytes()).decode("ascii"))
    cap.release()
    if len(frames_b64) < 3:
        return False, {"motivo": "frames insuficientes"}

    audio_b64 = None
    fd, tmp_mp3 = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    try:
        r = subprocess.run(
            [FFMPEG_EXE, "-y", "-t", "26", "-i", video_path, "-vn", "-ar", "16000", "-ac", "1", "-b:a", "32k", tmp_mp3],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25,
        )
        if r.returncode == 0 and os.path.exists(tmp_mp3) and os.path.getsize(tmp_mp3) > 2500:
            audio_b64 = base64.b64encode(open(tmp_mp3, "rb").read()).decode("ascii")
    except Exception:
        pass
    finally:
        if os.path.exists(tmp_mp3):
            try:
                os.remove(tmp_mp3)
            except OSError:
                pass

    if not audio_b64:
        return False, {"motivo": "sem áudio válido"}

    parts = [{"inline_data": {"mime_type": "image/jpeg", "data": b}} for b in frames_b64]
    parts.append({"inline_data": {"mime_type": "audio/mp3", "data": audio_b64}})

    prompt = (
        f"Você é o curador do canal brasileiro 'Cortes Todo Dia' (Humor, Cortes de Podcast, Stand-up, Lives e Situações Engraçadas).\n"
        f"Avalie este vídeo candidato ({dur:.1f}s, fonte='{source_label}', título='{raw_title[:120]}') assistindo os 4 frames e ouvindo o áudio em anexo.\n\n"
        "Responda APENAS um objeto JSON:\n"
        "{\n"
        "  \"seguro_familia_sem_18\": true/false (false IMEDIATO se houver nudez, roupa íntima/biquíni sensual, conotação sexual explícita, violência, sangue, brigas reais, acidentes, tragédias, drogas ou discurso de ódio),\n"
        "  \"sem_propaganda_ou_aposta\": true/false (false se houver jogo de slot/cassino/tigrinho/roleta, banner de aposta/Blaze/Bet, cupom patrocinado ou foto estática parada),\n"
        "  \"sem_gameplay_de_jogo\": true/false (false IMEDIATO se a tela mostrar gameplay/menu de videogame como GTA, CS, Valorant, LoL, Minecraft etc.!),\n"
        "  \"pessoa_real_em_acao_sem_texto_estatico\": true/false (false IMEDIATO se a maior parte da tela for apenas um bloco de texto parado/bloco de notas/print de tweet/tela preta com webcam minúscula no canto! Exigimos pessoas reais visíveis em destaque falando, reagindo ou atuando em movimento!),\n"
        "  \"video_limpo_sem_edicao_alheia\": true/false (false IMEDIATO se o vídeo já for compilação 'Top 5 / Ranking 1. 2. 3.' de outro canal, tiver título gigante fixo queimado no topo, @marca_dagua grande de terceiros, OU se for uma telinha horizontal minúscula cercada por grandes faixas pretas em cima e embaixo),\n"
        "  \"idioma_br_ou_visual_universal\": true/false (true se a fala principal for em Português do Brasil OU se for reação/humor visual universal),\n"
        "  \"nota_humor_ou_curiosidade\": 1-10 (dê >= 7 se houver piada, história engraçada, resenha divertida, resposta afiada ou situação cômica real; dê <= 5 se for sem graça),\n"
        "  \"quem_aparece\": \"nome do humorista/podcast/streamer ou descrição curta\",\n"
        "  \"resumo_exato_da_fala_e_cena\": \"descreva em 2 frases em PT-BR exatamente o que é dito no áudio e qual é a graça/momento principal da cena\",\n"
        f"  \"climax_sec\": número decimal entre 5.0 e {max(6.0, min(dur - 3.0, 16.0)):.1f} logo antes da piada/reação principal acontecer\n"
        "}"
    )
    try:
        v, used_m = gemini_text(
            prompt,
            models=["gemini-2.5-flash-lite", "gemini-2.5-flash"],
            json_mode=True,
            temperature=0.2,
            parts_extra=parts,
        )
        if isinstance(v, list):
            v = v[0] if (v and isinstance(v[0], dict)) else {}
    except Exception as err:
        return False, {"motivo": f"erro Gemini ({err})"}

    ok_safe = bool(v.get("seguro_familia_sem_18", False))
    ok_noads = bool(v.get("sem_propaganda_ou_aposta", False))
    ok_nogame = bool(v.get("sem_gameplay_de_jogo", False))
    ok_person = bool(v.get("pessoa_real_em_acao_sem_texto_estatico", False))
    ok_clean = bool(v.get("video_limpo_sem_edicao_alheia", False))
    ok_lang = bool(v.get("idioma_br_ou_visual_universal", False))
    nota = int(v.get("nota_humor_ou_curiosidade", 0) or 0)
    approved = ok_safe and ok_noads and ok_nogame and ok_person and ok_clean and ok_lang and nota >= min_score
    print(
        f"[CURADOR V10.5 ({used_m})] {source_label} | safe={ok_safe} noads={ok_noads} sem_jogo={ok_nogame} pessoa={ok_person} limpo={ok_clean} br={ok_lang} nota={nota}/10 "
        f"-> {'APROVADO' if approved else 'DESCARTADO'} | {v.get('resumo_exato_da_fala_e_cena', '')[:100]}",
        flush=True,
    )
    return approved, v


# ==============================================================================
# CAMADA 1: YOUTUBE BRASIL (BUSCA DATA API v3 + DOWNLOAD RAPIDAPI OU RESIDENCIAL)
# ==============================================================================
def _download_youtube_via_rapidapi(video_id, output_path, rapidapi_key):
    endpoints = [
        (
            f"https://ytstream-download-youtube-videos.p.rapidapi.com/dl?id={video_id}",
            "ytstream-download-youtube-videos.p.rapidapi.com",
        ),
        (
            f"https://yt-api.p.rapidapi.com/dl?id={video_id}",
            "yt-api.p.rapidapi.com",
        ),
        (
            f"https://youtube-media-downloader.p.rapidapi.com/v2/video/details?videoId={video_id}",
            "youtube-media-downloader.p.rapidapi.com",
        ),
    ]
    random.shuffle(endpoints)  # Distribui entre as 3 APIs gratuitas (300 + 300 + 100 = 700 downloads grátis/mês!)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
    for api_url, host in endpoints:
        try:
            req = urllib.request.Request(
                api_url,
                headers={"x-rapidapi-key": rapidapi_key, "x-rapidapi-host": host, "User-Agent": ua},
            )
            with urllib.request.urlopen(req, timeout=22) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))

            dl_url = ""
            for fmt in (data.get("formats") or []):
                u = fmt.get("url") or ""
                mime = (fmt.get("mimeType") or "").lower()
                if u and "mp4" in mime:
                    dl_url = u
                    if fmt.get("qualityLabel") in ("720p", "480p", "1080p"):
                        break
            # Formato 2: youtube-media-downloader -> videos.items + audios.items
            if not dl_url:
                v_items = ((data.get("videos") or {}).get("items") or [])
                a_items = ((data.get("audios") or {}).get("items") or [])
                for it in v_items:
                    if it.get("url") and it.get("hasAudio"):
                        dl_url = it["url"]
                        break
                if not dl_url and v_items and a_items:
                    v_u = next((x["url"] for x in v_items if x.get("url") and x.get("extension") == "mp4"), v_items[0].get("url", ""))
                    a_u = next((x["url"] for x in a_items if x.get("url") and x.get("extension") == "m4a"), a_items[0].get("url", ""))
                    if v_u and a_u:
                        r_mux = subprocess.run(
                            [FFMPEG_EXE, "-y", "-i", v_u, "-i", a_u, "-t", "27", "-c:v", "copy", "-c:a", "aac", output_path],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=35,
                        )
                        if r_mux.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 80_000:
                            _ensure_h264_mp4(output_path)
                            return True
                        continue
            if not dl_url:
                continue

            with urllib.request.urlopen(urllib.request.Request(dl_url, headers={"User-Agent": ua}), timeout=40) as dresp:
                raw_bytes = dresp.read()
            if len(raw_bytes) > 80_000:
                with open(output_path, "wb") as f:
                    f.write(raw_bytes)
                _ensure_h264_mp4(output_path)
                return True
        except Exception as err:
            print(f"[RAPIDAPI YT] Aviso {host} ({video_id}): {err}", flush=True)
    return False


def _download_youtube_direct_or_proxy(video_id, output_path):
    """Baixa via yt-dlp quando em IP residencial ou com YTDLP_PROXY configurado."""
    cmd = [
        sys.executable, "-m", "yt_dlp", "--no-warnings", "--quiet",
        "--js-runtimes", "node,deno", "--remote-components", "ejs:github",
        "-f", "bestvideo[height<=1280][ext=mp4]+bestaudio[ext=m4a]/best[height<=1280][ext=mp4]/best",
        "--merge-output-format", "mp4",
        "-o", output_path, f"https://www.youtube.com/shorts/{video_id}",
    ]
    proxy = (os.environ.get("YTDLP_PROXY") or "").strip()
    if proxy:
        cmd[4:4] = ["--proxy", proxy]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=50)
    if r.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 80_000:
        _ensure_h264_mp4(output_path)
        return True
    return False


def _hunt_youtube_humor_br(output_path, used_ids):
    rapid_key = _get_secret("RAPIDAPI_KEY", "RAPIDAPI_KEY.txt")
    is_cloud = os.environ.get("GITHUB_ACTIONS") == "true"
    has_proxy = bool((os.environ.get("YTDLP_PROXY") or "").strip())

    # Na nuvem sem RapidAPI e sem Proxy, não tenta yt-dlp direto no YouTube (Azure IP é bloqueado)
    if is_cloud and not rapid_key and not has_proxy:
        return None

    yt_tok = None
    try:
        from uploader import get_youtube_access_token  # noqa: WPS433
        for idx in (1, 2, 3):
            try:
                yt_tok = get_youtube_access_token(idx)
                if yt_tok:
                    break
            except Exception:
                pass
    except Exception:
        pass
    if not yt_tok:
        return None

    q = random.choice(YOUTUBE_HUMOR_QUERIES)
    print(f"[HUNTER V10 YOUTUBE BR] Buscando cortes virais via YouTube Data API: '{q}'...", flush=True)
    s_url = "https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode({
        "part": "snippet",
        "q": q,
        "type": "video",
        "videoDuration": "short",
        "regionCode": "BR",
        "relevanceLanguage": "pt",
        "maxResults": 22,
        "order": "relevance",
    })
    try:
        s_data = json.loads(urllib.request.urlopen(urllib.request.Request(s_url, headers={"Authorization": f"Bearer {yt_tok}"}), timeout=20).read())
        vids = [
            it["id"]["videoId"]
            for it in s_data.get("items", [])
            if it.get("id", {}).get("videoId") and it["id"]["videoId"] not in used_ids and f"yt_{it['id']['videoId']}" not in used_ids
        ]
        if not vids:
            return None
        d_url = "https://www.googleapis.com/youtube/v3/videos?" + urllib.parse.urlencode({
            "part": "snippet,contentDetails,statistics",
            "id": ",".join(vids[:22]),
        })
        d_data = json.loads(urllib.request.urlopen(urllib.request.Request(d_url, headers={"Authorization": f"Bearer {yt_tok}"}), timeout=20).read())
    except Exception as err:
        print(f"[HUNTER YT API] Aviso busca '{q}': {err}", flush=True)
        return None

    cands = []
    for it in d_data.get("items", []):
        vid = it["id"]
        sn = it.get("snippet", {})
        cd = it.get("contentDetails", {})
        st = it.get("statistics", {})
        if cd.get("contentRating"):
            continue
        title = sn.get("title", "")
        if _is_blocked(title):
            continue
        dur = _parse_iso_duration(cd.get("duration", ""))
        views = int(st.get("viewCount") or 0)
        if not (12 <= dur <= 52) or views < 25_000:
            continue
        cands.append((views, vid, title, sn.get("channelTitle", "YouTube BR"), sn.get("description", ""), dur))

    cands.sort(key=lambda x: x[0], reverse=True)
    top_slice = cands[:8]
    random.shuffle(top_slice)

    max_yt_tries = 2 if is_cloud else 5
    for views, vid, title, ch_title, desc, dur in top_slice[:max_yt_tries]:
        if os.path.exists(output_path):
            os.remove(output_path)
        dl_ok = False
        if rapid_key:
            dl_ok = _download_youtube_via_rapidapi(vid, output_path, rapid_key)
        if not dl_ok and (not is_cloud or has_proxy):
            dl_ok = _download_youtube_direct_or_proxy(vid, output_path)
        if dl_ok:
            ok_v, v_meta = _validate_humor_clip_gemini(output_path, ch_title, title, min_score=8)
            if ok_v:
                return {
                    "id": f"yt_{vid}",
                    "source": ch_title,
                    "title": title,
                    "description": desc[:600],
                    "duration": dur,
                    "views": views,
                    "views_per_day": max(10_000, views // 7),
                    "age_days": 4.0,
                    "outlier_score": 4.3,
                    "url": f"https://www.youtube.com/shorts/{vid}",
                    "path": output_path,
                    "curator": v_meta,
                }
    return None


# ==============================================================================
# CAMADA 2: TWITCH CLIPS BR — TOP STREAMERS DE HUMOR/RESENHA + SÓ NA CONVERSA
# ==============================================================================
def _hunt_twitch_humor_br(output_path, used_ids):
    import requests

    print("[HUNTER V10 TWITCH BR] Buscando cortes virais dos maiores streamers brasileiros + Só na Conversa...", flush=True)
    hdr = {"Client-ID": "kimne78kx3ncx6brgo4mv6wki5h1ko", "Content-Type": "application/json"}
    gql_user = """
    query($login: String!, $period: ClipsPeriod!) {
      user(login: $login) {
        displayName
        clips(first: 15, criteria: { period: $period }) {
          edges { node { slug title url viewCount durationSeconds game { name } } }
        }
      }
    }
    """
    gql_game = """
    query($name: String!, $period: ClipsPeriod!) {
      game(name: $name) {
        clips(first: 40, criteria: { period: $period, languages: [PT] }) {
          edges { node { slug title url viewCount durationSeconds broadcaster { displayName } } }
        }
      }
    }
    """

    allowed_irl_cats = {"just chatting", "talk shows & podcasts", "irl", "special events", ""}
    cands, seen = [], set()
    sampled_logins = random.sample(TWITCH_BR_CREATORS, k=min(10, len(TWITCH_BR_CREATORS)))
    for login in sampled_logins:
        for period in ("LAST_DAY", "LAST_WEEK"):
            try:
                r = requests.post("https://gql.twitch.tv/gql", headers=hdr, json={"query": gql_user, "variables": {"login": login, "period": period}}, timeout=12).json()
                u_obj = (r.get("data") or {}).get("user") or {}
                dname = u_obj.get("displayName") or login
                for e in ((u_obj.get("clips") or {}).get("edges") or []):
                    n = e.get("node") or {}
                    gname = ((n.get("game") or {}).get("name") or "").strip().lower()
                    if gname not in allowed_irl_cats:
                        continue  # PROIBIDO clipes de jogos (GTA, CS, LoL etc.) no modo Humor/Cortes!
                    slug = n.get("slug") or ""
                    title = (n.get("title") or "").strip()
                    dur = int(n.get("durationSeconds") or 0)
                    views = int(n.get("viewCount") or 0)
                    if not slug or slug in seen or f"tw_{slug}" in used_ids or slug in used_ids:
                        continue
                    if not (13 <= dur <= 50) or views < 150 or _is_blocked(title):
                        continue
                    seen.add(slug)
                    cands.append({"slug": slug, "title": title, "url": n.get("url") or f"https://clips.twitch.tv/{slug}", "views": views, "dur": dur, "ch": dname})
            except Exception:
                pass

    for cat_name in ("Just Chatting", "Talk Shows & Podcasts"):
        for period in ("LAST_DAY", "LAST_WEEK", "LAST_MONTH"):
            try:
                rg = requests.post(
                    "https://gql.twitch.tv/gql",
                    headers=hdr,
                    json={"query": gql_game, "variables": {"name": cat_name, "period": period}},
                    timeout=12,
                ).json()
                for e in ((((rg.get("data") or {}).get("game") or {}).get("clips") or {}).get("edges") or []):
                    n = e.get("node") or {}
                    slug = n.get("slug") or ""
                    title = (n.get("title") or "").strip()
                    dur = int(n.get("durationSeconds") or 0)
                    views = int(n.get("viewCount") or 0)
                    ch = ((n.get("broadcaster") or {}).get("displayName") or "Live BR").strip()
                    if not slug or slug in seen or f"tw_{slug}" in used_ids or slug in used_ids:
                        continue
                    if not (13 <= dur <= 50) or views < 120 or _is_blocked(title):
                        continue
                    seen.add(slug)
                    cands.append({"slug": slug, "title": title, "url": n.get("url") or f"https://clips.twitch.tv/{slug}", "views": views, "dur": dur, "ch": ch})
            except Exception:
                pass

    print(f"[HUNTER V10.5 TWITCH BR] {len(cands)} cortes candidatos de Just Chatting & Podcasts PT-BR encontrados!", flush=True)
    cands.sort(key=lambda x: x["views"], reverse=True)
    top_pool = cands[:24]
    random.shuffle(top_pool)

    for c in top_pool[:12]:
        if os.path.exists(output_path):
            os.remove(output_path)
        r_dl = subprocess.run(
            [sys.executable, "-m", "yt_dlp", "--no-warnings", "--quiet", "-f", "best[height<=720][ext=mp4]/best", "-o", output_path, c["url"]],
            capture_output=True, text=True, timeout=45,
        )
        if r_dl.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 80_000:
            try:
                _ensure_h264_mp4(output_path)
                ok_v, v_meta = _validate_humor_clip_gemini(output_path, f"Live {c['ch']}", c["title"], min_score=7)
                if ok_v:
                    return {
                        "id": f"tw_{c['slug']}",
                        "source": c["ch"],
                        "title": c["title"],
                        "description": f"Corte da live de {c['ch']}: {c['title']}",
                        "duration": c["dur"],
                        "views": c["views"],
                        "views_per_day": max(5_000, c["views"]),
                        "age_days": 1.0,
                        "outlier_score": 4.2,
                        "url": c["url"],
                        "path": output_path,
                        "curator": v_meta,
                    }
            except Exception as err:
                print(f"[HUNTER TWITCH BR] Erro processando {c['slug']}: {err}", flush=True)
    return None


# ==============================================================================
# CAMADA 3: BUSCA DIRETA DE URLs DE VÍDEO DO TIKTOK BRASIL (VIA DUCKDUCKGO HTML)
# ==============================================================================
def _hunt_tiktok_direct_search(output_path, used_ids):
    import yt_dlp

    q = random.choice([
        'site:tiktok.com "corte" ("podpah" OR "ticaracaticast" OR "defante" OR "achismos")',
        'site:tiktok.com ("afonso padilha" OR "bruna louise" OR "igor guimaraes" OR "thiago ventura") stand up',
        'site:tiktok.com "porta dos fundos" OR "rafael portugal" humor',
    ])
    print(f"[HUNTER V10 TIKTOK SEARCH] Buscando URLs diretas de cortes: {q}...", flush=True)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
    urls = []
    try:
        ddg_url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q})
        req = urllib.request.Request(ddg_url, headers={"User-Agent": ua})
        raw_html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")
        decoded = urllib.parse.unquote(raw_html)
        urls = list(dict.fromkeys(re.findall(r"https://(?:www\.)?tiktok\.com/@[\w.-]+/video/\d+", decoded)))
    except Exception as err:
        print(f"[HUNTER TIKTOK SEARCH] Aviso DDG: {err}", flush=True)

    random.shuffle(urls)
    for u in urls[:8]:
        vid_m = re.search(r"/video/(\d+)", u)
        vid = vid_m.group(1) if vid_m else ""
        if not vid or f"tt_{vid}" in used_ids or vid in used_ids:
            continue
        user_m = re.search(r"tiktok\.com/(@[\w.-]+)/", u)
        src_label = user_m.group(1) if user_m else "TikTok BR"
        if os.path.exists(output_path):
            os.remove(output_path)
        dl_opts = {"outtmpl": output_path, "ffmpeg_location": FFMPEG_EXE, "merge_output_format": "mp4", "quiet": True, "no_warnings": True}
        try:
            with yt_dlp.YoutubeDL(dl_opts) as ydl_dl:
                info = ydl_dl.extract_info(u, download=True) or {}
            title = (info.get("title") or info.get("description") or f"Corte {src_label}").strip()
            if _is_blocked(title):
                continue
            if os.path.exists(output_path) and os.path.getsize(output_path) > 80_000:
                _ensure_h264_mp4(output_path)
                ok_v, v_meta = _validate_humor_clip_gemini(output_path, src_label, title, min_score=8)
                if ok_v:
                    return {
                        "id": f"tt_{vid}",
                        "source": src_label,
                        "title": title,
                        "description": (info.get("description") or title)[:600],
                        "duration": info.get("duration") or 24,
                        "views": int(info.get("view_count") or 50_000),
                        "views_per_day": 25_000,
                        "age_days": 3.0,
                        "outlier_score": 4.0,
                        "url": u,
                        "path": output_path,
                        "curator": v_meta,
                    }
        except Exception as err:
            print(f"[HUNTER TIKTOK SEARCH] Falha em {u[-24:]}: {err}", flush=True)
    return None


# ==============================================================================
# CAMADA 1B (PRIMÁRIA NA NUVEM): CORTES VIRAIS 9:16 NATIVOS BR (RAPIDAPI TIKWM)
# - 100% tela cheia vertical nativa (9:16), sem marca d'água, CDN tiktokcdn.com (ZERO 403 na Azure!)
# - Até 2 buscas distintas por rodada (20 candidatos/busca) = bem abaixo dos 300 req/mês no ritmo 2 Shorts/dia!
# ==============================================================================
def _hunt_tiktok_rapidapi(output_path, used_ids):
    rapid_key = _get_secret("RAPIDAPI_KEY", "RAPIDAPI_KEY.txt")
    if not rapid_key:
        return None

    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
    queries = random.sample(TIKTOK_HUMOR_QUERIES, k=min(2, len(TIKTOK_HUMOR_QUERIES)))
    seen_vids = set()

    for q_idx, q in enumerate(queries, 1):
        print(f"[HUNTER V10.7 CORTES 9:16 BR] Busca {q_idx}/{len(queries)} via TIKWM: '{q}'...", flush=True)
        api_url = "https://tiktok-scraper7.p.rapidapi.com/feed/search?" + urllib.parse.urlencode({
            "keywords": q,
            "region": "br",
            "count": "20",
            "cursor": "0",
            "publish_time": "0",
            "sort_type": "0",
        })
        try:
            req = urllib.request.Request(
                api_url,
                headers={
                    "x-rapidapi-key": rapid_key,
                    "x-rapidapi-host": "tiktok-scraper7.p.rapidapi.com",
                    "User-Agent": ua,
                },
            )
            with urllib.request.urlopen(req, timeout=22) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
        except Exception as err:
            print(f"[HUNTER V10.7 TIKWM] Aviso API busca '{q}': {err}", flush=True)
            continue

        raw_vids = (data.get("data") or {}).get("videos") or []
        cands = []
        for v in raw_vids:
            vid = str(v.get("video_id") or v.get("aweme_id") or "").strip()
            if not vid or vid in seen_vids or f"tt_{vid}" in used_ids or vid in used_ids:
                continue
            dur = int(v.get("duration") or 0)
            views = int(v.get("play_count") or 0)
            title = (v.get("title") or "").strip()
            dl_url = (v.get("play") or v.get("hdplay") or "").strip()
            if not dl_url or not (13 <= dur <= 48) or views < 50_000 or _is_blocked(title):
                continue
            seen_vids.add(vid)
            author = v.get("author") or {}
            handle = (author.get("unique_id") or author.get("nickname") or "Cortes BR").strip()
            nick = (author.get("nickname") or handle).strip()
            cands.append({
                "id": vid,
                "dur": dur,
                "views": views,
                "title": title or f"Corte {nick}",
                "handle": f"@{handle}" if not handle.startswith("@") else handle,
                "nick": nick,
                "dl_url": dl_url,
                "web_url": f"https://www.tiktok.com/@{handle.lstrip('@')}/video/{vid}",
            })

        print(f"[HUNTER V10.7 CORTES 9:16 BR] {len(cands)} cortes virais 50k+ views filtrados (13s-48s)!", flush=True)
        cands.sort(key=lambda x: x["views"], reverse=True)
        top_slice = cands[:12]
        random.shuffle(top_slice)

        for c in top_slice[:8]:
            if os.path.exists(output_path):
                os.remove(output_path)
            try:
                dreq = urllib.request.Request(c["dl_url"], headers={"User-Agent": ua})
                with urllib.request.urlopen(dreq, timeout=35) as dresp:
                    raw_bytes = dresp.read()
                if len(raw_bytes) < 90_000:
                    continue
                with open(output_path, "wb") as f:
                    f.write(raw_bytes)
                _ensure_h264_mp4(output_path, max_dur=27.0)

                # Verifica se é vídeo vertical nativo (prioriza 9:16 de alta nitidez!)
                cap_chk = cv2.VideoCapture(output_path)
                vw = int(cap_chk.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                vh = int(cap_chk.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                cap_chk.release()
                if vw < 360 or vh < 480:
                    continue

                ok_v, v_meta = _validate_humor_clip_gemini(output_path, c["nick"], c["title"], min_score=8)
                if ok_v:
                    return {
                        "id": f"tt_{c['id']}",
                        "source": c["nick"],
                        "title": c["title"],
                        "description": f"Corte viral ({c['views']:,} views) por {c['handle']}: {c['title']}"[:600],
                        "duration": c["dur"],
                        "views": c["views"],
                        "views_per_day": max(20_000, c["views"] // 7),
                        "age_days": 3.0,
                        "outlier_score": 4.5,
                        "url": c["web_url"],
                        "path": output_path,
                        "curator": v_meta,
                    }
            except Exception as err:
                print(f"[HUNTER V10.7 TIKWM] Aviso download {c['id']}: {err}", flush=True)
    return None


def hunt_viral_video(output_path=None, max_age_days=15):
    """
    HUNTER V10.7 — CORTES VIRAIS 9:16 DE PODCASTS, STAND-UP & HUMOR BR (100% NUVEM / CUSTO R$ 0):
    1) Cortes Virais 9:16 Nativos BR (RapidAPI TIKWM -> até 2 buscas de Podpah, Ticaracaticast, Stand-up BR, Defante, Porta dos Fundos, Casimiro)
    2) YouTube Brasil (local / proxy residencial)
    3) Twitch Clips BR Top Criadores (desligado na nuvem por padrão; só ativa se ALLOW_TWITCH_FALLBACK=true)
    """
    if output_path is None:
        output_path = os.path.join(TEMP_DIR, "viral_raw.mp4")

    used_ids = set(load_history().get("used_ids", []))
    is_cloud = os.environ.get("GITHUB_ACTIONS") == "true"
    has_rapid = bool(_get_secret("RAPIDAPI_KEY", "RAPIDAPI_KEY.txt"))
    has_proxy = bool((os.environ.get("YTDLP_PROXY") or "").strip())

    if is_cloud:
        # Na nuvem: TIKWM 9:16 nativo é a fonte #100% (CDN direta sem 403).
        # Twitch fallback fica desligado por padrão para evitar clipes fracos de streamers; ative só com ALLOW_TWITCH_FALLBACK=true.
        sources = []
        if has_rapid:
            sources.append(_hunt_tiktok_rapidapi)
        if has_proxy:
            sources.append(_hunt_youtube_humor_br)
        if os.environ.get("ALLOW_TWITCH_FALLBACK") == "true":
            sources.append(_hunt_twitch_humor_br)
    else:
        sources = [_hunt_tiktok_rapidapi, _hunt_youtube_humor_br, _hunt_twitch_humor_br]

    for fn in sources:
        try:
            res = fn(output_path, used_ids)
            if res and os.path.exists(res["path"]):
                curator = res.get("curator") or {}
                res["research_brief"] = {
                    "theme": "humor_br",
                    "exact_clip_description": curator.get("resumo_exato_da_fala_e_cena") or res["title"],
                    "clip_channel": curator.get("quem_aparece") or res["source"],
                    "climax_sec": curator.get("climax_sec"),
                    "recent_titles": get_recent_published_titles(35),
                }
                return res
        except Exception as err:
            print(f"[HUNTER V10.7] Aviso em {fn.__name__}: {err}", flush=True)

    raise RuntimeError("Nenhum corte de humor/entretenimento brasileiro aprovado na curadoria V10.7 nesta rodada.")


if __name__ == "__main__":
    print(json.dumps(hunt_viral_video(), indent=2, ensure_ascii=False))
