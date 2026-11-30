import base64
import json
import os
import subprocess
import tempfile
import cv2
import imageio_ffmpeg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()


def get_gemini_key():
    env_key = os.environ.get("GEMINI_API_KEY")
    if env_key:
        return env_key.strip()
    secret_file = os.path.join(ROOT_DIR, "_render_secrets", "1_GEMINI_API_KEY.txt")
    if os.path.exists(secret_file):
        with open(secret_file, "r", encoding="utf-8") as f:
            return f.read().strip()
    raise RuntimeError("GEMINI_API_KEY não encontrada.")


def extract_video_frames_b64(video_path, num_frames=8):
    cap = cv2.VideoCapture(video_path)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    duration = total_frames / fps if total_frames > 0 else 20.0

    frames_b64 = []
    if total_frames > 0:
        indices = [int(total_frames * (i / (num_frames - 1))) for i in range(num_frames)]
        indices[-1] = max(0, total_frames - 2)
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ret, frame = cap.read()
            if ret:
                h, w = frame.shape[:2]
                scale = 576 / max(h, w)
                if scale < 1.0:
                    frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
                _, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 84])
                frames_b64.append(base64.b64encode(buf).decode("utf-8"))
    cap.release()
    return frames_b64, duration


def extract_audio_mp3_b64(video_path, max_sec=28):
    """Extrai o áudio leve (mono 16kHz 32kbps MP3) para o Gemini ouvir falas/piadas reais do vídeo."""
    tmp_mp3 = None
    try:
        fd, tmp_mp3 = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        proc = subprocess.run(
            [
                FFMPEG_EXE, "-y", "-t", str(max_sec), "-i", video_path,
                "-vn", "-ar", "16000", "-ac", "1", "-b:a", "32k", tmp_mp3,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=25,
        )
        if proc.returncode == 0 and os.path.exists(tmp_mp3) and os.path.getsize(tmp_mp3) > 512:
            with open(tmp_mp3, "rb") as f:
                return base64.b64encode(f.read()).decode("utf-8")
    except Exception as e:
        print(f"[BRAIN] Aviso ao extrair áudio (seguindo só com frames): {e}")
    finally:
        if tmp_mp3 and os.path.exists(tmp_mp3):
            try:
                os.remove(tmp_mp3)
            except Exception:
                pass
    return None


def generate_react_script(video_path, original_title="Corte Viral", original_desc="", research_brief=None):
    theme = ((research_brief or {}).get("theme") or os.environ.get("CHANNEL_THEME", "humor_br")).strip().lower()
    frames_b64, duration = extract_video_frames_b64(video_path, num_frames=8)
    audio_b64 = extract_audio_mp3_b64(video_path, max_sec=28)

    climax_hint = (research_brief or {}).get("climax_sec")
    max_inter = min(max(duration - 3.5, 5.5), 15.5)
    if climax_hint:
        mid_default = round(min(max(float(climax_hint), 4.5), max_inter), 1)
    else:
        mid_default = round(min(max(duration * 0.48, 4.5), max_inter), 1)

    audio_note = (
        "Você também está OUVINDO O ÁUDIO REAL do corte em anexo! Comente especificamente a fala/piada/situação dita no vídeo."
        if audio_b64
        else "Analise visualmente cada frame em detalhe para comentar exatamente o que acontece."
    )

    exact_desc = (research_brief or {}).get("exact_clip_description") or original_title
    clip_ch = (research_brief or {}).get("clip_channel") or "Criador"
    recent_titles = (research_brief or {}).get("recent_titles") or []
    recent_block = ""
    if recent_titles:
        recent_block = (
            "\nTÍTULOS JÁ USADOS RECENTEMENTE NO CANAL (PROIBIDO REPETIR ESTRUTURA OU PALAVRAS PARECIDAS!):\n"
            + "\n".join(f"- {t}" for t in recent_titles[:15])
        )

    if theme != "gta6":
        prompt = f"""Você é o roteirista-chefe do canal brasileiro 'Cortes Todo Dia' (Humor, Cortes de Podcasts, Stand-up, Resenhas e Situações Inusitadas — Formato A: Narrador Comentador Transformativo).
Você está assistindo 8 frames cronológicos e ouvindo o áudio real de um corte de {duration:.1f} segundos.
{audio_note}

CONTEXTO REAL DO CORTE AUDITADO:
- Quem aparece / Fonte: "{clip_ch}"
- O que acontece de verdade na fala/cena: "{exact_desc}"
- Título original: "{original_title}"
{recent_block}

REGRAS DE OURO (TRANSFORMAÇÃO FAIR USE + RETENÇÃO ACIMA DE 70%):
1. FALE 100% SOBRE O FATO CONCRETO DA CENA/ÁUDIO:
   - Cite o detalhe real da história, a pergunta absurda ou a reação da pessoa na cena.
   - PROIBIDO usar frases vazias de robô que servem pra qualquer vídeo ("Olha que vídeo engraçado", "Você não vai acreditar", "Veja até o final", "Isso aqui é surreal").
2. TOM BRASILEIRO ESPONTÂNEO E HUMANO:
   - Fale como um amigo brasileiro contando/comentando o corte de forma rápida, natural e afiada (sem forçar gíria artificial).
3. TÍTULO ÚNICO DE ALTA CURIOSIDADE (ZERO SPAM REPETITIVO!):
   - Crie um `yt_title` ESPECÍFICO sobre a situação ou pessoa do corte (ex: "A resposta dele deixou a bancada muda 😂 #shorts", "Quando o cliente pede desconto na hora errada 💀 #shorts", "O Defante travou o entrevistado com uma pergunta 😂 #shorts").
   - PROIBIDO títulos genéricos como "Vídeo insano!", "Olha isso!", "Isso é surreal!".

Crie as 3 intervenções curtas e magnéticas:
1. `hook_text` (5 a 8 palavras — ~1.8s a 2.3s): Contextualiza o absurdo/curiosidade da cena no segundo 0 SEM entregar a piada final!
2. `interrupt_sec` (decimal entre 4.5 e {max_inter:.1f}, sugestão={mid_default}): Segundo exato logo ANTES da punchline/desfecho para a nossa pausa dramática com zoom.
3. `interrupt_text` (5 a 9 palavras): Observação cirúrgica na pausa dramática apontando um detalhe da fala ou da expressão de quem está em cena.
4. `outro_text` (4 a 7 palavras): Pergunta rápida e específica sobre a situação para gerar debate nos comentários.
5. `reaction_mood`: Escolha UM entre: "rindo", "chocado", "pensativo", "impressionado".
6. `headline_top` (2 a 4 palavras curtas em MAIÚSCULAS): Gancho específico no topo para os primeiros 2s (sem entregar o final).
7. `yt_title`: Título magnético específico (35 a 82 chars) + 1 emoji + `#shorts`.
8. `yt_description`: Comentário curto e original sobre o momento + pergunta pros comentários + linha de crédito `Créditos / Corte: {clip_ch}` + `#shorts #cortes #humor #viral`.
9. `yt_tags`: 12 tags específicas misturando o nome de quem aparece/assunto + `"cortes"`, `"humor"`, `"memes brasil"`, `"podcast"`, `"shorts"`, `"cortes todo dia"`.

Responda APENAS JSON válido:
{{
  "theme": "humor_br",
  "clip_channel": "{clip_ch}",
  "headline_top": "...",
  "hook_text": "...",
  "interrupt_sec": {mid_default},
  "interrupt_text": "...",
  "outro_text": "...",
  "reaction_mood": "rindo",
  "yt_title": "...",
  "yt_description": "...",
  "yt_tags": ["cortes", "humor", "shorts", "viral"]
}}"""
    else:
        prompt = f"""Você é um criador gamer brasileiro de YouTube Shorts analisando 8 frames ({duration:.1f}s) de GTA 6: "{exact_desc}" ({clip_ch}).
{audio_note}
Responda APENAS JSON válido com headline_top, hook_text, interrupt_sec ({mid_default}), interrupt_text, outro_text, reaction_mood, yt_title (com #gta6 #shorts), yt_description e yt_tags."""

    parts = [{"text": prompt}]
    for b64 in frames_b64:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})
    if audio_b64:
        parts.append({"inline_data": {"mime_type": "audio/mp3", "data": audio_b64}})

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.72, "responseMimeType": "application/json"},
    }

    from producao.gemini_client import gemini_generate  # noqa: WPS433

    print("[BRAIN V10] Gerando roteiro transformativo afiado com áudio + visão...", flush=True)
    data = gemini_generate(payload, models=["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.1-flash-lite"])
    text_resp = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    if text_resp.startswith("```"):
        text_resp = text_resp.strip("`")
        if text_resp.lower().startswith("json"):
            text_resp = text_resp[4:].strip()
    script = json.loads(text_resp)
    if isinstance(script, list) and script and isinstance(script[0], dict):
        script = script[0]
    script["theme"] = theme
    script["clip_channel"] = clip_ch
    script["video_duration"] = duration
    script["model_used"] = data.get("_model", "gemini-2.5-flash")
    script["used_audio_context"] = bool(audio_b64)
    try:
        from producao.agentes import AgenteAuditorViral  # noqa: WPS433

        script = AgenteAuditorViral.auditar_e_otimizar_viralizacao(script, formato="short")
    except Exception as e_aud:
        print(f"[BRAIN] Aviso Auditor Viral: {e_aud}")
    return script
