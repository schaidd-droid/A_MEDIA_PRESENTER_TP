#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A Media Presenter TP — Teleprompter
====================================
Programa irmão do "A Media Presenter — Cronômetro & Relógio".

Carrega o áudio de uma música e a letra, sincroniza a rolagem da letra
com a música (transcrição automática da letra com IA, modo Timing
manual ou sincronização automática por batidas), mostra o
teleprompter numa prévia, manda para o telão em tela cheia e exporta
um vídeo MP4 com a letra rolando.

Dependências: PySide6, numpy, imageio-ffmpeg (este último só para
exportar MP4; se não estiver presente, o programa procura um ffmpeg
instalado no sistema) e faster-whisper (transcrição automática; o
modelo de IA é baixado na primeira utilização).
"""

import json
import math
import os
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

APP_NAME = "A Media Presenter TP"
APP_VERSION = "1.1.0"
WINDOW_TITLE = "A Media Presenter TP — Teleprompter"
LOGO_FILE = "a_media_presenter_tp_logo.png"

# ---------------------------------------------------------------------------
# Pastas de dados / log de erros / configurações
# ---------------------------------------------------------------------------

def app_data_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    folder = base / "A_Media_Presenter_TP"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return folder


def log_error(context: str, exc: BaseException | None = None) -> None:
    try:
        path = app_data_dir() / "app_errors.log"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"[{context}] ")
            if exc is not None:
                fh.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
            fh.write("\n")
    except Exception:
        pass


def load_settings() -> dict:
    try:
        path = app_data_dir() / "settings.json"
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        log_error("load_settings", exc)
    return {}


def save_settings(data: dict) -> None:
    try:
        path = app_data_dir() / "settings.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        log_error("save_settings", exc)


def find_logo() -> Path | None:
    """Procura o logo ao lado do .py e, no aplicativo compilado, no pacote."""
    candidates = []
    try:
        if getattr(sys, "frozen", False):
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidates.append(Path(meipass))
            candidates.append(Path(sys.executable).resolve().parent)
        else:
            candidates.append(Path(__file__).resolve().parent)
    except Exception:
        pass
    candidates.append(Path.cwd())
    for folder in candidates:
        try:
            fp = folder / LOGO_FILE
            if fp.is_file() and fp.stat().st_size > 100:
                return fp
        except Exception:
            continue
    return None


# ---------------------------------------------------------------------------
# Tempo: formatação e leitura
# ---------------------------------------------------------------------------

def fmt_time(seconds: float | None, millis: bool = False) -> str:
    if seconds is None or seconds < 0 or math.isnan(seconds):
        return "--:--.---" if millis else "--:--"
    total_ms = int(round(seconds * 1000))
    m, rem = divmod(total_ms, 60000)
    s, ms = divmod(rem, 1000)
    if millis:
        return f"{m:02d}:{s:02d}.{ms:03d}"
    return f"{m:02d}:{s:02d}"


def parse_time(text: str) -> float | None:
    """Aceita 'mm:ss.mmm', 'mm:ss', 'ss.mmm' ou segundos puros."""
    text = (text or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        if ":" in text:
            parts = text.split(":")
            if len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            return None
        return float(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Modelo das linhas da letra
# ---------------------------------------------------------------------------

class LyricLine:
    # words: lista de (início, fim, palavra) da transcrição, ou None
    __slots__ = ("text", "time", "words")

    def __init__(self, text: str, time: float | None = None, words=None):
        self.text = text
        self.time = time
        self.words = words

    def set_time(self, new_time: float | None) -> None:
        """Define o tempo da linha deslocando junto os tempos das palavras."""
        if new_time is not None and self.time is not None and self.words:
            delta = float(new_time) - float(self.time)
            if delta:
                self.words = [(max(0.0, s + delta), max(0.0, e + delta), w)
                              for (s, e, w) in self.words]
        self.time = new_time

    def to_dict(self) -> dict:
        data = {"text": self.text, "time": self.time}
        if self.words:
            data["words"] = [[s, e, w] for (s, e, w) in self.words]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "LyricLine":
        t = data.get("time")
        words = None
        raw_words = data.get("words")
        if raw_words:
            try:
                words = [(float(s), float(e), str(w)) for s, e, w in raw_words]
            except Exception:
                words = None
        return cls(str(data.get("text", "")),
                   float(t) if t is not None else None, words)


class TPModel:
    """Lista de linhas com tempos + operações de timing (testável sem GUI)."""

    def __init__(self):
        self.lines: list[LyricLine] = []

    def set_text(self, text: str) -> None:
        self.lines = [LyricLine(ln.strip()) for ln in text.splitlines() if ln.strip()]

    def texts(self) -> list[str]:
        return [ln.text for ln in self.lines]

    def times(self) -> list[float | None]:
        return [ln.time for ln in self.lines]

    def words_list(self) -> list:
        return [ln.words for ln in self.lines]

    def stamp(self, index: int, position: float) -> int:
        """Marca a linha `index` com `position` (segundos). Devolve o próximo índice."""
        if 0 <= index < len(self.lines):
            self.lines[index].set_time(max(0.0, float(position)))
            return min(index + 1, len(self.lines) - 1) if self.lines else 0
        return index

    def current_index_at(self, position: float) -> int:
        """Índice da linha atual no instante dado (-1 antes da primeira marcada)."""
        idx = -1
        for i, ln in enumerate(self.lines):
            if ln.time is not None and ln.time <= position:
                idx = i
            elif ln.time is not None and ln.time > position:
                break
        return idx

    def nudge(self, index: int, delta: float) -> None:
        if 0 <= index < len(self.lines) and self.lines[index].time is not None:
            self.lines[index].set_time(
                max(0.0, self.lines[index].time + delta))

    def insert_after(self, index: int, text: str = "Nova linha") -> int:
        pos = index + 1 if 0 <= index < len(self.lines) else len(self.lines)
        t = None
        if 0 <= index < len(self.lines) and self.lines[index].time is not None:
            t = self.lines[index].time + 1.0
        self.lines.insert(pos, LyricLine(text, t))
        return pos

    def delete(self, index: int) -> None:
        if 0 <= index < len(self.lines):
            del self.lines[index]


# ---------------------------------------------------------------------------
# Transcrição automática: agrupar palavras em frases de videokê
# ---------------------------------------------------------------------------

LANGUAGE_NAMES = {
    "pt": "português", "en": "inglês", "es": "espanhol",
    "fr": "francês", "de": "alemão", "it": "italiano",
}

# Opções da interface: (rótulo, valor passado ao faster-whisper)
WHISPER_MODELS = [
    ("Rápido (base)", "base"),
    ("Equilibrado (small)", "small"),
    ("Melhor p/ canto (medium)", "medium"),
]
WHISPER_LANGUAGES = [
    ("Automático", None),
    ("Português", "pt"),
    ("Inglês", "en"),
    ("Espanhol", "es"),
    ("Francês", "fr"),
    ("Alemão", "de"),
    ("Italiano", "it"),
]


def group_words_into_lines(segments, max_chars: int = 48,
                           max_seconds: float = 6.0,
                           pause_seconds: float = 0.8):
    """
    Agrupa as palavras transcritas em frases de videokê.

    `segments`: lista de dicts {"start", "end", "text",
    "words": [(início, fim, palavra), ...]} (formato do faster-whisper
    já convertido). Quebra a frase nas fronteiras de segmento, em
    pausas maiores que `pause_seconds`, ao passar de `max_chars`
    caracteres ou de `max_seconds` de duração.

    Devolve lista de dicts {"text", "time", "words"} com tempos
    crescentes e os tempos de cada palavra preservados.
    """
    lines = []
    current: list[tuple[float, float, str]] = []

    def flush():
        if current:
            text = " ".join(w for (_s, _e, w) in current).strip()
            if text:
                lines.append({"text": text,
                              "time": float(current[0][0]),
                              "words": list(current)})
            current.clear()

    for segment in segments or []:
        words = []
        for item in segment.get("words") or []:
            start, end, word = item
            word = str(word).strip()
            if word:
                words.append((float(start), float(end), word))
        if not words:
            # Segmento sem tempos de palavra: vira frase pelo texto/tempo
            text = str(segment.get("text") or "").strip()
            if text:
                flush()
                lines.append({"text": text,
                              "time": float(segment.get("start") or 0.0),
                              "words": None})
            continue
        for start, end, word in words:
            if current:
                prev_end = current[-1][1]
                line_text_len = sum(len(w) for (_s, _e, w) in current) \
                    + len(current)  # espaços entre as palavras
                too_long = line_text_len + len(word) > max_chars
                too_slow = end - current[0][0] > max_seconds
                paused = start - prev_end > pause_seconds
                if paused or too_long or too_slow:
                    flush()
            current.append((start, end, word))
        flush()  # fronteira de segmento fecha a frase
    flush()
    lines.sort(key=lambda ln: ln["time"])
    return lines


# ---------------------------------------------------------------------------
# Detecção de batidas (só numpy): envelope de onsets + tempo + DP
# ---------------------------------------------------------------------------

def onset_envelope(samples, sample_rate: int):
    """Envelope de onsets por fluxo espectral. Devolve (envelope, hop_segundos)."""
    import numpy as np

    x = np.asarray(samples, dtype=np.float64).ravel()
    if x.size == 0 or sample_rate <= 0:
        return np.zeros(0), 256 / 44100.0
    # Remove DC e normaliza
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x))) or 1.0
    x = x / peak

    win = 1024
    hop = 256
    if x.size < win:
        x = np.pad(x, (0, win - x.size))
    n_frames = 1 + (x.size - win) // hop
    window = np.hanning(win)
    # STFT vetorizada com stride tricks
    from numpy.lib.stride_tricks import sliding_window_view

    frames = sliding_window_view(x, win)[::hop][:n_frames] * window
    mag = np.abs(np.fft.rfft(frames, axis=1))
    # Fluxo espectral: só aumentos de energia, em escala log
    log_mag = np.log1p(100.0 * mag)
    diff = np.diff(log_mag, axis=0)
    flux = np.sum(np.maximum(diff, 0.0), axis=1)
    flux = np.concatenate([[0.0], flux])
    # Suavização leve (média móvel de 3) e normalização 0..1
    if flux.size >= 3:
        flux = np.convolve(flux, np.ones(3) / 3.0, mode="same")
    top = float(np.max(flux)) if flux.size else 0.0
    if top > 0:
        flux = flux / top
    return flux, hop / float(sample_rate)


def estimate_tempo_bpm(envelope, hop_seconds: float,
                       min_bpm: float = 40.0, max_bpm: float = 200.0) -> float:
    """Estima o BPM por autocorrelação do envelope de onsets."""
    import numpy as np

    env = np.asarray(envelope, dtype=np.float64)
    if env.size < 8 or hop_seconds <= 0:
        return 120.0
    env = env - float(np.mean(env))
    n = 1 << int(np.ceil(np.log2(2 * env.size)))
    spec = np.fft.rfft(env, n)
    autocorr = np.fft.irfft(spec * np.conj(spec), n)[: env.size]
    if autocorr[0] > 0:
        autocorr = autocorr / autocorr[0]

    min_lag = max(1, int(round(60.0 / max_bpm / hop_seconds)))
    max_lag = min(env.size - 1, int(round(60.0 / min_bpm / hop_seconds)))
    if max_lag <= min_lag:
        return 120.0
    lags = np.arange(min_lag, max_lag + 1)
    bpms = 60.0 / (lags * hop_seconds)
    # Prior suave centrado em 120 BPM: evita escolher metade/dobro do tempo
    prior = np.exp(-0.5 * (np.log2(bpms / 120.0) / 0.9) ** 2)
    scores = autocorr[min_lag:max_lag + 1] * prior
    best = int(np.argmax(scores))
    lag = float(lags[best])
    if 0 < best < len(scores) - 1:
        a, b, c = scores[best - 1], scores[best], scores[best + 1]
        denom = a - 2 * b + c
        if denom != 0:
            lag += 0.5 * (a - c) / denom
    return float(60.0 / (lag * hop_seconds))


def track_beats(envelope, hop_seconds: float, bpm: float):
    """Rastreamento de batidas por programação dinâmica (estilo Ellis)."""
    import numpy as np

    env = np.asarray(envelope, dtype=np.float64)
    if env.size == 0 or bpm <= 0 or hop_seconds <= 0:
        return np.zeros(0)
    period = 60.0 / bpm / hop_seconds  # período em frames
    lo = max(1, int(round(period * 0.5)))
    hi = max(lo + 1, int(round(period * 2.0)))
    taus = np.arange(lo, hi + 1)
    # Penalidade por desviar do período esperado
    penalty = -30.0 * (np.log(taus / period) ** 2)

    score = np.full(env.size, -np.inf)
    back = np.full(env.size, -1, dtype=int)
    score[:lo] = env[:lo]
    for i in range(lo, env.size):
        cand_idx = i - taus
        valid = cand_idx >= 0
        cand = np.where(valid, score[np.maximum(cand_idx, 0)] + penalty, -np.inf)
        j = int(np.argmax(cand))
        if np.isfinite(cand[j]):
            score[i] = env[i] + cand[j]
            back[i] = int(cand_idx[j])
        else:
            score[i] = env[i]
    # Melhor ponto final: maior score no último período
    tail_start = max(0, env.size - int(round(period)))
    end = tail_start + int(np.argmax(score[tail_start:]))
    beats_idx = []
    i = end
    while i >= 0:
        beats_idx.append(i)
        i = int(back[i]) if back[i] >= 0 else -1
        if len(beats_idx) > env.size:  # proteção
            break
    beats_idx.reverse()
    # Refina cada batida para o pico local do envelope (±2 frames)
    refined = []
    for idx in beats_idx:
        a = max(0, idx - 2)
        b = min(env.size, idx + 3)
        refined.append(a + int(np.argmax(env[a:b])))
    # O fluxo espectral sobe quando a janela (1024 amostras = 4 hops)
    # começa a enxergar o ataque; o centro da janela fica 2 hops depois
    # do início do frame.
    beats = (np.array(sorted(set(refined)), dtype=np.float64) + 2.0) * hop_seconds
    return beats


def analyze_beats(samples, sample_rate: int) -> dict:
    """Análise completa: devolve {'bpm': float, 'beats': np.array de segundos}."""
    env, hop_s = onset_envelope(samples, sample_rate)
    bpm = estimate_tempo_bpm(env, hop_s)
    beats = track_beats(env, hop_s, bpm)
    if beats.size >= 8:
        import numpy as np

        median_step = float(np.median(np.diff(beats)))
        if median_step > 0:
            bpm = 60.0 / median_step
    # Se o rastreamento rendeu poucas batidas, gera grade regular no BPM
    duration = len(samples) / float(sample_rate) if sample_rate else 0.0
    if beats.size < 4 and duration > 2 and bpm > 0:
        step = 60.0 / bpm
        beats = _regular_grid(env, hop_s, step, duration)
    return {"bpm": float(bpm), "beats": beats}


def _regular_grid(envelope, hop_seconds: float, step: float, duration: float):
    """Grade regular de batidas com a melhor fase (maior soma de onsets)."""
    import numpy as np

    best_phase, best_sum = 0.0, -1.0
    for phase in np.linspace(0, step, 40, endpoint=False):
        times = np.arange(phase, duration, step)
        idx = np.clip((times / hop_seconds).astype(int), 0, max(0, len(envelope) - 1))
        total = float(np.sum(envelope[idx])) if len(envelope) else 0.0
        if total > best_sum:
            best_sum, best_phase = total, float(phase)
    return np.arange(best_phase, duration, step)


def assign_lines_to_beats(line_texts, beats, start_time: float,
                          mode: str = "proporcional", duration: float | None = None):
    """
    Distribui as linhas nas batidas a partir de `start_time`.
    mode: 'proporcional' | '1' | '2' | '4' (batidas por linha).
    Devolve lista de tempos (segundos), estritamente crescente.
    """
    import numpy as np

    beats = np.asarray(beats, dtype=np.float64)
    n = len(line_texts)
    if n == 0:
        return []
    if beats.size == 0:
        # Sem batidas detectadas: espaça de 2 em 2 segundos
        return [float(start_time + 2.0 * i) for i in range(n)]

    start_idx = int(np.searchsorted(beats, start_time))
    if start_idx >= beats.size:
        start_idx = beats.size - 1
    avail = beats[start_idx:]

    times: list[float] = []
    if mode in ("1", "2", "4"):
        step = int(mode)
        for i in range(n):
            j = i * step
            if j < avail.size:
                times.append(float(avail[j]))
            else:
                # Acabaram as batidas: continua no passo médio
                period = float(np.median(np.diff(beats))) if beats.size > 1 else 0.5
                extra = j - (avail.size - 1)
                times.append(float(avail[-1] + extra * period))
    else:  # proporcional ao tamanho da linha
        weights = np.array([max(4, len(t.strip())) for t in line_texts], dtype=np.float64)
        end_time = float(duration) if duration else float(beats[-1])
        end_time = max(end_time, float(avail[0]) + 1.0)
        span = end_time - float(avail[0])
        cum = np.concatenate([[0.0], np.cumsum(weights)[:-1]])
        targets = float(avail[0]) + span * (cum / float(np.sum(weights)))
        for target in targets:
            j = int(np.argmin(np.abs(avail - target)))
            times.append(float(avail[j]))

    # Garante estritamente crescente (mínimo +0,05s entre linhas)
    for i in range(1, len(times)):
        if times[i] <= times[i - 1]:
            times[i] = times[i - 1] + 0.05
    return times


# ---------------------------------------------------------------------------
# Desenho do teleprompter (usado na prévia, no telão e na exportação MP4)
# ---------------------------------------------------------------------------

COLORS = {
    "Branco": "#ffffff",
    "Verde": "#39ff6a",
    "Amarelo": "#ffe14d",
    "Laranja": "#ff9a3c",
}


def _wrapped_rows(text: str, font, width: int) -> int:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QFontMetrics

    fm = QFontMetrics(font)
    rect = fm.boundingRect(QRect(0, 0, max(50, width), 100000),
                           Qt.AlignHCenter | Qt.TextWordWrap, text or " ")
    line_h = max(1, fm.lineSpacing())
    return max(1, int(math.ceil(rect.height() / line_h)))


def line_slot_heights(texts, width: int, font_px: int):
    """Altura (px) que cada linha ocupa na largura/fonte dadas."""
    from PySide6.QtGui import QFont

    font = QFont()
    font.setPixelSize(max(10, int(font_px)))
    font.setBold(True)
    heights = []
    for text in texts:
        rows = _wrapped_rows(text, font, width)
        heights.append(rows * font_px * 1.35 + font_px * 0.55)
    return heights


def scroll_offset_at(texts, times, position: float, width: int, font_px: int):
    """
    Deslocamento vertical (px) para o instante `position`, com rolagem
    suave interpolando entre os centros das linhas. Devolve
    (offset, índice_atual).
    """
    if not texts:
        return 0.0, -1
    heights = line_slot_heights(texts, width, font_px)
    centers = []
    acc = 0.0
    for h in heights:
        centers.append(acc + h / 2.0)
        acc += h

    known = [(t, i) for i, t in enumerate(times) if t is not None]
    if not known:
        return centers[0], -1
    if position <= known[0][0]:
        return centers[known[0][1]], -1
    for k in range(len(known)):
        t_cur, i_cur = known[k]
        if k + 1 < len(known):
            t_next, i_next = known[k + 1]
            if t_cur <= position < t_next:
                frac = (position - t_cur) / max(0.001, t_next - t_cur)
                # Suaviza (ease in-out) para a rolagem não "pular"
                frac = frac * frac * (3 - 2 * frac)
                offset = centers[i_cur] + (centers[i_next] - centers[i_cur]) * frac
                return offset, i_cur
        else:
            return centers[i_cur], i_cur
    return centers[known[-1][1]], known[-1][1]


def _paint_karaoke_line(painter, margin: int, slot_top: float,
                        slot_height: float, text_w: int, words,
                        position: float, font_px: int,
                        color_hex: str) -> None:
    """
    Desenha a linha atual palavra por palavra (videokê): palavras já
    cantadas na cor de destaque, a palavra do momento em branco/negrito
    (mais brilhante) e as próximas na cor de destaque esmaecida.
    Quebra em fileiras visuais medindo cada palavra.
    """
    from PySide6.QtGui import QColor, QFont, QFontMetrics

    font = QFont()
    font.setPixelSize(max(10, int(font_px)))
    font.setBold(True)
    fm = QFontMetrics(font)
    space_w = fm.horizontalAdvance(" ")

    # Monta as fileiras visuais (quebra gananciosa por largura)
    rows: list[list[tuple[float, float, str, int]]] = []
    row: list[tuple[float, float, str, int]] = []
    row_w = 0
    for (start, end, word) in words:
        word_w = fm.horizontalAdvance(word)
        extra = word_w if not row else space_w + word_w
        if row and row_w + extra > text_w:
            rows.append(row)
            row, row_w = [], 0
            extra = word_w
        row.append((start, end, word, word_w))
        row_w += extra
    if row:
        rows.append(row)
    if not rows:
        return

    line_h = fm.lineSpacing()
    block_h = line_h * len(rows)
    y = slot_top + max(0.0, (slot_height - block_h) / 2.0) + fm.ascent()

    sung_color = QColor(color_hex)
    # Palavra do momento: branco bem brilhante (laranja se a cor já é branca)
    current_color = QColor("#ff9a3c" if color_hex.lower() == "#ffffff"
                           else "#ffffff")
    upcoming_color = QColor(color_hex)
    upcoming_color.setAlpha(105)

    painter.setFont(font)
    for row in rows:
        total_w = sum(w for (_s, _e, _word, w) in row) \
            + space_w * (len(row) - 1)
        x = margin + max(0.0, (text_w - total_w) / 2.0)
        for (start, end, word, word_w) in row:
            if end <= position:
                painter.setPen(sung_color)
            elif start <= position < end:
                painter.setPen(current_color)
            else:
                painter.setPen(upcoming_color)
            painter.drawText(int(round(x)), int(round(y)), word)
            x += word_w + space_w
        y += line_h


def paint_tp(painter, width: int, height: int, texts, times, position: float,
             font_px: int, color_hex: str, duration: float = 0.0,
             title: str = "", words_list=None, karaoke: bool = True) -> None:
    """Desenha o teleprompter num QPainter (widget ou QImage da exportação)."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont

    painter.fillRect(0, 0, width, height, QColor("#000000"))
    margin = int(width * 0.06)
    text_w = max(100, width - 2 * margin)

    if not texts:
        font = QFont()
        font.setPixelSize(max(16, int(font_px * 0.7)))
        painter.setFont(font)
        painter.setPen(QColor("#8a93a6"))
        painter.drawText(QRect(margin, 0, text_w, height),
                         Qt.AlignCenter | Qt.TextWordWrap,
                         "Carregue o áudio e a letra para começar")
        return

    offset, current = scroll_offset_at(texts, times, position, text_w, font_px)
    heights = line_slot_heights(texts, text_w, font_px)
    center_y = height / 2.0

    acc = 0.0
    for i, text in enumerate(texts):
        slot_top = center_y + (acc - offset)
        acc += heights[i]
        if slot_top > height or slot_top + heights[i] < 0:
            continue
        dist = abs(i - current) if current >= 0 else abs(i - 0) + 1
        if i == current:
            scale, alpha, bold = 1.0, 255, True
            color = QColor(color_hex)
        elif dist == 1:
            scale, alpha, bold = 0.72, 200, False
            color = QColor("#cfd6e4")
        elif dist == 2:
            scale, alpha, bold = 0.60, 140, False
            color = QColor("#9aa3b8")
        else:
            scale, alpha, bold = 0.52, 90, False
            color = QColor("#6b7386")
        color.setAlpha(alpha)
        words = None
        if karaoke and i == current and words_list is not None \
                and i < len(words_list):
            words = words_list[i]
        if words:
            _paint_karaoke_line(painter, margin, slot_top, heights[i],
                                text_w, words, position, font_px, color_hex)
            continue
        font = QFont()
        font.setPixelSize(max(10, int(font_px * scale)))
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(QRect(margin, int(slot_top), text_w, int(heights[i])),
                         Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, text)

    # Barra de progresso
    if duration and duration > 0:
        bar_h = max(4, int(height * 0.008))
        frac = min(1.0, max(0.0, position / duration))
        painter.fillRect(0, height - bar_h, width, bar_h, QColor("#232936"))
        painter.fillRect(0, height - bar_h, int(width * frac), bar_h,
                         QColor("#ff7a1a"))
    if title:
        font = QFont()
        font.setPixelSize(max(12, int(height * 0.022)))
        painter.setFont(font)
        painter.setPen(QColor("#5c6478"))
        painter.drawText(QRect(margin, int(height * 0.015), text_w, int(height * 0.05)),
                         Qt.AlignHCenter, title)


# ---------------------------------------------------------------------------
# Widgets Qt (importados aqui para as funções puras acima ficarem testáveis)
# ---------------------------------------------------------------------------

from PySide6.QtCore import QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction, QColor, QFont, QGuiApplication, QIcon, QImage, QKeySequence,
    QPainter, QPixmap, QShortcut,
)
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat, QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressDialog, QPushButton, QScrollArea, QSizePolicy, QSlider,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QHeaderView, QAbstractItemView,
)


class TPView(QWidget):
    """Prévia / telão do teleprompter."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.texts: list[str] = []
        self.times: list = []
        self.words_list: list = []
        self.karaoke = True
        self.position = 0.0
        self.duration = 0.0
        self.font_px = 44
        self.color_hex = COLORS["Verde"]
        self.title = ""

    def set_state(self, texts, times, position, duration, font_px, color_hex,
                  title="", words_list=None, karaoke=True):
        self.texts = texts
        self.times = times
        self.words_list = words_list or []
        self.karaoke = karaoke
        self.position = position
        self.duration = duration
        self.font_px = font_px
        self.color_hex = color_hex
        self.title = title
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        paint_tp(painter, self.width(), self.height(), self.texts, self.times,
                 self.position, self.font_px, self.color_hex,
                 self.duration, self.title,
                 words_list=self.words_list, karaoke=self.karaoke)
        painter.end()


class BeatsStrip(QWidget):
    """Faixa com batidas, marcadores de linha e playhead. Clique busca no áudio."""

    seek_requested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(46)
        self.setMaximumHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.beats = []
        self.line_times = []
        self.duration = 0.0
        self.position = 0.0
        self.setToolTip("Batidas detectadas (cinza), linhas da letra (laranja). Clique para buscar.")

    def set_data(self, beats, line_times, duration, position):
        self.beats = list(beats)
        self.line_times = [t for t in line_times if t is not None]
        self.duration = duration
        self.position = position
        self.update()

    def _x(self, t: float) -> float:
        if self.duration <= 0:
            return 0.0
        return 6 + (self.width() - 12) * min(1.0, max(0.0, t / self.duration))

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#141926"))
        painter.setPen(QColor("#2a3247"))
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)
        if self.duration > 0:
            painter.setPen(QColor("#55607a"))
            for b in self.beats:
                x = int(self._x(float(b)))
                painter.drawLine(x, 8, x, self.height() - 18)
            painter.setPen(QColor("#ff7a1a"))
            for t in self.line_times:
                x = int(self._x(float(t)))
                painter.drawLine(x, self.height() - 16, x, self.height() - 4)
            painter.setPen(QColor("#39ff6a"))
            x = int(self._x(self.position))
            painter.drawLine(x, 2, x, self.height() - 2)
        else:
            painter.setPen(QColor("#8a93a6"))
            painter.drawText(self.rect(), Qt.AlignCenter,
                             "As batidas aparecem aqui depois de carregar o áudio")
        painter.end()

    def mousePressEvent(self, event):
        if self.duration > 0:
            frac = (event.position().x() - 6) / max(1, self.width() - 12)
            self.seek_requested.emit(min(1.0, max(0.0, frac)) * self.duration)


# ---------------------------------------------------------------------------
# Análise de batidas em thread separada
# ---------------------------------------------------------------------------

class BeatAnalysisThread(QThread):
    finished_ok = Signal(float, object)   # bpm, beats (np.array)
    failed = Signal(str)

    def __init__(self, samples, sample_rate, parent=None):
        super().__init__(parent)
        self._samples = samples
        self._sr = sample_rate

    def run(self):
        try:
            result = analyze_beats(self._samples, self._sr)
            self.finished_ok.emit(result["bpm"], result["beats"])
        except Exception as exc:
            log_error("analyze_beats", exc)
            self.failed.emit(str(exc))


# ---------------------------------------------------------------------------
# Transcrição automática da letra (faster-whisper, em thread separada)
# ---------------------------------------------------------------------------

def whisper_models_dir() -> Path:
    folder = app_data_dir() / "models"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return folder


def whisper_model_downloaded(model_size: str) -> bool:
    """True se o modelo já foi baixado para a pasta de dados do programa."""
    folder = whisper_models_dir() / f"models--Systran--faster-whisper-{model_size}"
    try:
        return folder.is_dir() and any(folder.rglob("model.bin"))
    except Exception:
        return False


class TranscribeThread(QThread):
    progress = Signal(int, str)          # percentual, mensagem de status
    finished_ok = Signal(object, str)    # linhas agrupadas, idioma detectado
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, audio_path, model_size, language, parent=None):
        super().__init__(parent)
        self.audio_path = audio_path
        self.model_size = model_size
        self.language = language        # None = automático
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _decode_audio_16k(self):
        """
        Decodifica o áudio para PCM mono 16 kHz (float32) com o ffmpeg.
        Passar as amostras ao faster-whisper evita depender do PyAV,
        cuja API mudou e quebrou a decodificação interna dele.
        Devolve None se não der (aí o faster-whisper tenta pelo caminho).
        """
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            return None
        try:
            import numpy as np

            proc = subprocess.run(
                [ffmpeg, "-v", "error", "-i", self.audio_path,
                 "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=600)
            if proc.returncode != 0 or not proc.stdout:
                return None
            samples = np.frombuffer(proc.stdout, dtype=np.float32)
            return samples if samples.size else None
        except Exception as exc:
            log_error("transcribe_decode", exc)
            return None

    def run(self):
        try:
            from faster_whisper import WhisperModel
        except Exception as exc:
            log_error("transcribe_import", exc)
            self.failed.emit(
                "O componente de transcrição (faster-whisper) não está "
                "instalado neste computador.\n\n"
                "Instale com:  pip install faster-whisper\n"
                "e tente de novo. O restante do programa continua "
                "funcionando normalmente.")
            return
        try:
            if whisper_model_downloaded(self.model_size):
                self.progress.emit(
                    0, "Carregando o modelo de IA…")
            else:
                self.progress.emit(
                    0, "Baixando modelo de IA (só na primeira vez)…")
            model = WhisperModel(
                self.model_size, device="cpu", compute_type="int8",
                download_root=str(whisper_models_dir()))
            if self._cancel:
                self.cancelled.emit()
                return
            self.progress.emit(0, "Transcrevendo a letra…")
            audio_input = self._decode_audio_16k()
            if audio_input is None:
                audio_input = self.audio_path
            segments_iter, info = model.transcribe(
                audio_input,
                language=self.language,
                word_timestamps=True,
                vad_filter=False,   # canto: não cortar trechos "silenciosos"
                beam_size=5,
            )
            duration = float(getattr(info, "duration", 0.0) or 0.0)
            segments = []
            for segment in segments_iter:
                if self._cancel:
                    self.cancelled.emit()
                    return
                words = [(float(w.start), float(w.end), w.word)
                         for w in (segment.words or [])]
                segments.append({
                    "start": float(segment.start),
                    "end": float(segment.end),
                    "text": segment.text or "",
                    "words": words,
                })
                if duration > 0:
                    percent = int(min(99, 100 * float(segment.end) / duration))
                    self.progress.emit(percent, "Transcrevendo a letra…")
            if self._cancel:
                self.cancelled.emit()
                return
            lines = group_words_into_lines(segments)
            language = str(getattr(info, "language", "") or "")
            self.progress.emit(100, "Transcrição pronta.")
            self.finished_ok.emit(lines, language)
        except Exception as exc:
            log_error("transcribe_run", exc)
            if self._cancel:
                self.cancelled.emit()
                return
            self.failed.emit(
                "Não consegui transcrever este áudio.\n\n"
                f"Detalhe: {exc}\n\n"
                "Na primeira utilização o programa baixa o modelo de IA — "
                "confira a conexão com a internet e tente de novo. "
                "O restante do programa continua funcionando normalmente.")


# ---------------------------------------------------------------------------
# Exportação MP4 (QImage + QPainter -> ffmpeg, com o áudio original)
# ---------------------------------------------------------------------------

def find_ffmpeg() -> str | None:
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass
    return shutil.which("ffmpeg")


class ExportThread(QThread):
    progress = Signal(int, int)       # frame atual, total de frames
    finished_ok = Signal(str)         # caminho do MP4
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, out_path, audio_path, texts, times, duration,
                 width, height, font_px, color_hex, title="", fps=30,
                 words_list=None, karaoke=True, parent=None):
        super().__init__(parent)
        self.out_path = out_path
        self.audio_path = audio_path
        self.texts = texts
        self.times = times
        self.words_list = words_list or []
        self.karaoke = karaoke
        self.duration = max(0.1, float(duration))
        self.width = int(width)
        self.height = int(height)
        self.font_px = int(font_px)
        self.color_hex = color_hex
        self.title = title
        self.fps = int(fps)
        self._cancel = False
        self._proc = None

    def cancel(self):
        self._cancel = True
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass

    def run(self):
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            self.failed.emit(
                "Não encontrei o ffmpeg para gerar o MP4.\n\n"
                "Instale com:  pip install imageio-ffmpeg\n"
                "ou instale o ffmpeg no sistema e tente de novo.")
            return
        total_frames = max(1, int(round(self.duration * self.fps)))
        cmd = [
            ffmpeg, "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{self.width}x{self.height}",
            "-r", str(self.fps),
            "-i", "-",
        ]
        if self.audio_path and os.path.isfile(self.audio_path):
            cmd += ["-i", self.audio_path,
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-c:a", "aac", "-b:a", "192k"]
        cmd += [
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-r", str(self.fps), "-shortest",
            "-movflags", "+faststart",
            self.out_path,
        ]
        try:
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except Exception as exc:
            log_error("export_popen", exc)
            self.failed.emit(f"Não consegui iniciar o ffmpeg: {exc}")
            return

        try:
            for frame in range(total_frames):
                if self._cancel:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                    self.cancelled.emit()
                    return
                t = frame / self.fps
                image = QImage(self.width, self.height, QImage.Format_RGB888)
                image.fill(QColor("#000000"))
                painter = QPainter(image)
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setRenderHint(QPainter.TextAntialiasing)
                paint_tp(painter, self.width, self.height, self.texts,
                         self.times, t, self.font_px, self.color_hex,
                         self.duration, self.title,
                         words_list=self.words_list, karaoke=self.karaoke)
                painter.end()
                # Garante linhas sem padding para o rawvideo
                if image.bytesPerLine() != self.width * 3:
                    image = image.copy()
                data = bytes(image.bits())[: self.width * self.height * 3] \
                    if image.bytesPerLine() == self.width * 3 else self._pack(image)
                self._proc.stdin.write(data)
                if frame % 10 == 0 or frame == total_frames - 1:
                    self.progress.emit(frame + 1, total_frames)
            self._proc.stdin.close()
            stderr = self._proc.stderr.read().decode("utf-8", "replace")
            code = self._proc.wait()
            if self._cancel:
                self.cancelled.emit()
            elif code != 0:
                log_error("export_ffmpeg", RuntimeError(stderr[-2000:]))
                self.failed.emit("O ffmpeg falhou ao gerar o MP4.\n\n"
                                 + stderr.strip().splitlines()[-1] if stderr.strip()
                                 else "O ffmpeg falhou ao gerar o MP4.")
            else:
                self.finished_ok.emit(self.out_path)
        except BrokenPipeError:
            if self._cancel:
                self.cancelled.emit()
            else:
                self.failed.emit("A exportação foi interrompida (ffmpeg fechou).")
        except Exception as exc:
            log_error("export_run", exc)
            if self._cancel:
                self.cancelled.emit()
            else:
                self.failed.emit(f"Erro na exportação: {exc}")

    def _pack(self, image) -> bytes:
        w, h = image.width(), image.height()
        bpl = image.bytesPerLine()
        raw = bytes(image.bits())
        rows = [raw[y * bpl: y * bpl + w * 3] for y in range(h)]
        return b"".join(rows)


# ---------------------------------------------------------------------------
# Janela do telão (tela cheia no monitor escolhido)
# ---------------------------------------------------------------------------

class TelaoWindow(QWidget):
    closed = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("A Media Presenter TP — Telão")
        self.setStyleSheet("background:#000000;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.view = TPView(self)
        layout.addWidget(self.view)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# Janela principal
# ---------------------------------------------------------------------------

DARK_QSS = """
QMainWindow, QWidget { background:#10141f; color:#e8ecf5;
    font-family:'Segoe UI','Helvetica Neue',Arial,sans-serif; font-size:13px; }
QFrame#section { background:#171d2c; border:1px solid #26304a; border-radius:8px; }
QLabel#sectionTitle { color:#ff9a3c; font-weight:bold; font-size:12px; }
QLabel#hint { color:#8a93a6; font-size:11px; }
QPushButton { background:#232c44; color:#e8ecf5; border:1px solid #35436a;
    border-radius:6px; padding:6px 10px; }
QPushButton:hover { background:#2b3757; }
QPushButton:checked { background:#ff7a1a; color:#16100a; font-weight:bold;
    border-color:#ff9a3c; }
QPushButton#primary { background:#ff7a1a; color:#16100a; font-weight:bold;
    border-color:#ff9a3c; }
QPushButton#bigMark { background:#1d5c34; color:#eafff1; font-weight:bold;
    font-size:15px; padding:12px; border-color:#39ff6a; }
QComboBox, QLineEdit, QPlainTextEdit { background:#0d1119; color:#e8ecf5;
    border:1px solid #35436a; border-radius:6px; padding:4px 6px; }
QTableWidget { background:#0d1119; color:#e8ecf5; gridline-color:#26304a;
    selection-background-color:#2b3757; }
QHeaderView::section { background:#232c44; color:#e8ecf5; border:none; padding:4px; }
QSlider::groove:horizontal { height:6px; background:#26304a; border-radius:3px; }
QSlider::handle:horizontal { width:16px; margin:-5px 0; border-radius:8px;
    background:#ff7a1a; }
QScrollArea { border:none; }
QCheckBox { spacing:6px; }
QStatusBar { background:#171d2c; color:#cfd6e4; }
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.setStyleSheet(DARK_QSS)
        self.settings = load_settings()
        self.model = TPModel()
        self.audio_path: str | None = None
        self.duration = 0.0
        self.position = 0.0
        self.samples = None          # PCM mono float32 decodificado
        self.sample_rate = 0
        self.beats = []              # batidas detectadas (segundos)
        self.bpm = 0.0
        self.start_offset: float | None = None   # início da letra
        self.timing_mode = False
        self.timing_index = 0
        self.current_row = -1
        self.telao: TelaoWindow | None = None
        self._decoder = None
        self._decode_chunks: list = []
        self._analysis_thread = None
        self._export_thread = None
        self._transcribe_thread = None
        self._transcribe_pipeline = False   # transcrever e já gerar o MP4
        self._updating_table = False
        self._seeking = False

        # --- reprodutor de áudio ---
        self.player = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_out)
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_play_state)
        self.player.errorOccurred.connect(self._on_player_error)

        self._build_ui()
        self._apply_settings()

        # Atualiza prévia/telão/faixa de batidas ~20x por segundo
        self._tick = QTimer(self)
        self._tick.setInterval(50)
        self._tick.timeout.connect(self._refresh_views)
        self._tick.start()

        self.statusBar().showMessage(
            "Abra o áudio da música e a letra para começar.")
        self.showMaximized()

    # ------------------------------------------------------------------ UI
    def _section(self, title: str):
        frame = QFrame()
        frame.setObjectName("section")
        box = QVBoxLayout(frame)
        box.setContentsMargins(10, 8, 10, 10)
        box.setSpacing(6)
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        box.addWidget(label)
        return frame, box

    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 4)
        root.setSpacing(8)
        self.setCentralWidget(central)

        # ----- barra superior -----
        header = QHBoxLayout()
        title = QLabel("A Media Presenter TP")
        title.setStyleSheet("font-size:20px; font-weight:bold; color:#ffffff;")
        subtitle = QLabel("Teleprompter para a banda — letra sincronizada com a música")
        subtitle.setObjectName("hint")
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch(1)
        self.btn_open_telao = QPushButton("▶ ABRIR TELÃO")
        self.btn_open_telao.setObjectName("primary")
        self.btn_open_telao.clicked.connect(self.open_telao)
        self.btn_close_telao = QPushButton("■ FECHAR TELÃO")
        self.btn_close_telao.clicked.connect(self.close_telao)
        header.addWidget(self.btn_open_telao)
        header.addWidget(self.btn_close_telao)
        root.addLayout(header)

        # ----- corpo: controles | prévia | linhas -----
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)

        splitter.addWidget(self._build_controls())

        center = QWidget()
        center_box = QVBoxLayout(center)
        center_box.setContentsMargins(0, 0, 0, 0)
        center_box.setSpacing(6)
        self.preview = TPView()
        center_box.addWidget(self.preview, 1)
        self.beats_strip = BeatsStrip()
        self.beats_strip.seek_requested.connect(self.seek_seconds)
        center_box.addWidget(self.beats_strip)
        center_box.addLayout(self._build_transport())
        splitter.addWidget(center)

        splitter.addWidget(self._build_lines_panel())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([330, 640, 400])

    def _build_controls(self) -> QWidget:
        content = QWidget()
        box = QVBoxLayout(content)
        box.setContentsMargins(2, 2, 8, 2)
        box.setSpacing(8)

        # Logo no topo da coluna de controles
        self.lbl_logo = QLabel()
        self.lbl_logo.setAlignment(Qt.AlignCenter)
        self.lbl_logo.setMinimumHeight(56)
        self.lbl_logo.setMaximumHeight(84)
        logo_path = find_logo()
        if logo_path is not None:
            pm = QPixmap(str(logo_path))
            if not pm.isNull():
                self.lbl_logo.setPixmap(pm.scaledToHeight(80, Qt.SmoothTransformation))
                self.setWindowIcon(QIcon(str(logo_path)))
        if self.lbl_logo.pixmap() is None or self.lbl_logo.pixmap().isNull():
            self.lbl_logo.setText("A Media Presenter TP")
            self.lbl_logo.setStyleSheet(
                "font-size:18px; font-weight:bold; color:#ff9a3c;")
        box.addWidget(self.lbl_logo)

        # --- Áudio ---
        frame, sbox = self._section("ÁUDIO DA MÚSICA")
        self.btn_open_audio = QPushButton("Abrir áudio…")
        self.btn_open_audio.setToolTip("MP3, WAV, OGG, FLAC ou M4A")
        self.btn_open_audio.clicked.connect(self.open_audio_dialog)
        sbox.addWidget(self.btn_open_audio)
        self.lbl_audio = QLabel("Nenhum áudio carregado")
        self.lbl_audio.setObjectName("hint")
        self.lbl_audio.setWordWrap(True)
        sbox.addWidget(self.lbl_audio)
        vol_row = QHBoxLayout()
        vol_row.addWidget(QLabel("Volume"))
        self.slider_volume = QSlider(Qt.Horizontal)
        self.slider_volume.setRange(0, 100)
        self.slider_volume.setValue(80)
        self.slider_volume.valueChanged.connect(
            lambda v: self.audio_out.setVolume(v / 100.0))
        vol_row.addWidget(self.slider_volume, 1)
        sbox.addLayout(vol_row)
        box.addWidget(frame)

        # --- Transcrição automática (IA) ---
        frame, sbox = self._section("TRANSCRIÇÃO AUTOMÁTICA (IA)")
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("Modelo"))
        self.combo_model = QComboBox()
        self.combo_model.setMinimumWidth(90)
        self.combo_model.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for label, value in WHISPER_MODELS:
            self.combo_model.addItem(label, value)
        self.combo_model.setCurrentIndex(1)  # Equilibrado (small)
        model_row.addWidget(self.combo_model, 1)
        sbox.addLayout(model_row)
        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel("Idioma"))
        self.combo_language = QComboBox()
        self.combo_language.setMinimumWidth(90)
        self.combo_language.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for label, value in WHISPER_LANGUAGES:
            self.combo_language.addItem(label, value)
        lang_row.addWidget(self.combo_language, 1)
        sbox.addLayout(lang_row)
        self.btn_transcribe = QPushButton("🎤 Transcrever letra (IA)")
        self.btn_transcribe.setObjectName("primary")
        self.btn_transcribe.setToolTip(
            "Ouve o áudio carregado e escreve a letra já sincronizada, "
            "frase por frase, estilo videokê")
        self.btn_transcribe.clicked.connect(
            lambda: self.start_transcription(pipeline=False))
        sbox.addWidget(self.btn_transcribe)
        self.btn_transcribe_mp4 = QPushButton("🎬 Transcrever e gerar MP4")
        self.btn_transcribe_mp4.setToolTip(
            "Transcreve a letra e já exporta o vídeo MP4, sem parar "
            "para revisar")
        self.btn_transcribe_mp4.clicked.connect(
            lambda: self.start_transcription(pipeline=True))
        sbox.addWidget(self.btn_transcribe_mp4)
        hint = QLabel("Na primeira vez o modelo de IA é baixado (precisa de "
                      "internet). Depois funciona offline. Confira e "
                      "corrija a letra na tabela — canto com banda pode "
                      "gerar alguns erros.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        sbox.addWidget(hint)
        box.addWidget(frame)

        # --- Letra ---
        frame, sbox = self._section("LETRA")
        row = QHBoxLayout()
        self.btn_open_txt = QPushButton("Abrir .txt…")
        self.btn_open_txt.clicked.connect(self.open_txt_dialog)
        self.btn_open_pdf = QPushButton("Abrir .pdf…")
        self.btn_open_pdf.clicked.connect(self.open_pdf_dialog)
        row.addWidget(self.btn_open_txt)
        row.addWidget(self.btn_open_pdf)
        sbox.addLayout(row)
        self.txt_lyrics = QPlainTextEdit()
        self.txt_lyrics.setPlaceholderText(
            "…ou cole a letra aqui, uma linha por verso, e clique em Aplicar letra.")
        self.txt_lyrics.setMinimumHeight(110)
        self.txt_lyrics.setMaximumHeight(170)
        sbox.addWidget(self.txt_lyrics)
        self.btn_apply_lyrics = QPushButton("Aplicar letra")
        self.btn_apply_lyrics.clicked.connect(self.apply_lyrics)
        sbox.addWidget(self.btn_apply_lyrics)
        box.addWidget(frame)

        # --- Sincronização ---
        frame, sbox = self._section("SINCRONIZAÇÃO")
        self.btn_timing = QPushButton("Modo Timing (marcar com Espaço)")
        self.btn_timing.setCheckable(True)
        self.btn_timing.toggled.connect(self.set_timing_mode)
        sbox.addWidget(self.btn_timing)
        self.btn_mark = QPushButton("Marcar linha (Espaço)")
        self.btn_mark.setObjectName("bigMark")
        self.btn_mark.clicked.connect(self.mark_line)
        sbox.addWidget(self.btn_mark)
        hint = QLabel("No Modo Timing: toque a música e aperte Espaço no "
                      "começo de cada linha. Backspace volta uma linha.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        sbox.addWidget(hint)
        self.btn_set_start = QPushButton("Início da letra = posição atual")
        self.btn_set_start.clicked.connect(self.set_start_offset)
        sbox.addWidget(self.btn_set_start)
        self.lbl_start = QLabel("Início da letra: primeira batida detectada")
        self.lbl_start.setObjectName("hint")
        self.lbl_start.setWordWrap(True)
        sbox.addWidget(self.lbl_start)
        res_row = QHBoxLayout()
        res_row.addWidget(QLabel("Resolução"))
        self.combo_resolution = QComboBox()
        self.combo_resolution.setMinimumWidth(90)
        self.combo_resolution.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_resolution.addItems(
            ["Proporcional", "1 batida", "2 batidas", "Compasso (4 batidas)"])
        res_row.addWidget(self.combo_resolution, 1)
        sbox.addLayout(res_row)
        self.btn_auto_beats = QPushButton("🥁 Sincronizar por batidas")
        self.btn_auto_beats.setObjectName("primary")
        self.btn_auto_beats.clicked.connect(self.auto_sync_beats)
        sbox.addWidget(self.btn_auto_beats)
        self.lbl_bpm = QLabel("Batidas: ainda não analisadas")
        self.lbl_bpm.setObjectName("hint")
        self.lbl_bpm.setWordWrap(True)
        sbox.addWidget(self.lbl_bpm)
        box.addWidget(frame)

        # --- Aparência ---
        frame, sbox = self._section("APARÊNCIA DO TP")
        font_row = QHBoxLayout()
        font_row.addWidget(QLabel("Fonte"))
        self.slider_font = QSlider(Qt.Horizontal)
        self.slider_font.setRange(24, 90)
        self.slider_font.setValue(44)
        font_row.addWidget(self.slider_font, 1)
        self.lbl_font = QLabel("44")
        font_row.addWidget(self.lbl_font)
        self.slider_font.valueChanged.connect(
            lambda v: self.lbl_font.setText(str(v)))
        sbox.addLayout(font_row)
        color_row = QHBoxLayout()
        color_row.addWidget(QLabel("Cor da linha atual"))
        self.combo_color = QComboBox()
        self.combo_color.setMinimumWidth(90)
        self.combo_color.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_color.addItems(list(COLORS.keys()))
        self.combo_color.setCurrentText("Verde")
        color_row.addWidget(self.combo_color, 1)
        sbox.addLayout(color_row)
        self.chk_karaoke = QCheckBox("Destacar palavras (videokê)")
        self.chk_karaoke.setChecked(True)
        self.chk_karaoke.setToolTip(
            "Na linha atual, destaca as palavras conforme são cantadas "
            "(vale para a prévia, o telão e o MP4)")
        self.chk_karaoke.toggled.connect(lambda _v: self._refresh_views())
        sbox.addWidget(self.chk_karaoke)
        box.addWidget(frame)

        # --- Telão / exportação / projeto ---
        frame, sbox = self._section("TELÃO, VÍDEO E PROJETO")
        screen_row = QHBoxLayout()
        screen_row.addWidget(QLabel("Tela do telão"))
        self.combo_screen = QComboBox()
        self.combo_screen.setMinimumWidth(90)
        self.combo_screen.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        screen_row.addWidget(self.combo_screen, 1)
        sbox.addLayout(screen_row)
        self._fill_screens()
        exp_row = QHBoxLayout()
        exp_row.addWidget(QLabel("Vídeo MP4"))
        self.combo_export_res = QComboBox()
        self.combo_export_res.setMinimumWidth(90)
        self.combo_export_res.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_export_res.addItems(["1920×1080", "1280×720"])
        exp_row.addWidget(self.combo_export_res, 1)
        sbox.addLayout(exp_row)
        self.btn_export = QPushButton("Exportar MP4…")
        self.btn_export.clicked.connect(self.export_mp4_dialog)
        sbox.addWidget(self.btn_export)
        proj_row = QHBoxLayout()
        self.btn_save_project = QPushButton("Salvar projeto…")
        self.btn_save_project.clicked.connect(self.save_project_dialog)
        self.btn_open_project = QPushButton("Abrir projeto…")
        self.btn_open_project.clicked.connect(self.open_project_dialog)
        proj_row.addWidget(self.btn_save_project)
        proj_row.addWidget(self.btn_open_project)
        sbox.addLayout(proj_row)
        box.addWidget(frame)

        box.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setMinimumWidth(300)
        scroll.setMaximumWidth(380)
        self.controls_scroll = scroll
        return scroll

    def _build_transport(self):
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_restart = QPushButton("⏮")
        self.btn_restart.setToolTip("Voltar ao início (R)")
        self.btn_restart.clicked.connect(lambda: self.seek_seconds(0))
        self.btn_play = QPushButton("▶ Tocar")
        self.btn_play.setObjectName("primary")
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_stop = QPushButton("⏹")
        self.btn_stop.setToolTip("Parar")
        self.btn_stop.clicked.connect(self.stop_playback)
        self.lbl_time = QLabel("00:00 / 00:00")
        self.slider_seek = QSlider(Qt.Horizontal)
        self.slider_seek.setRange(0, 1000)
        self.slider_seek.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.slider_seek.sliderReleased.connect(self._seek_released)
        row.addWidget(self.btn_restart)
        row.addWidget(self.btn_play)
        row.addWidget(self.btn_stop)
        row.addWidget(self.lbl_time)
        row.addWidget(self.slider_seek, 1)
        return row

    def _build_lines_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(320)
        panel.setMaximumWidth(520)
        box = QVBoxLayout(panel)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        label = QLabel("LINHAS DA LETRA")
        label.setObjectName("sectionTitle")
        box.addWidget(label)
        hint = QLabel("Clique numa linha para ir ao tempo dela. "
                      "Tempo e texto são editáveis (mm:ss.mmm).")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        box.addWidget(hint)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["#", "Tempo", "Letra"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.cellClicked.connect(self._table_clicked)
        self.table.itemChanged.connect(self._table_item_changed)
        box.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.btn_nudge_back = QPushButton("−0,1s")
        self.btn_nudge_back.setToolTip("Adiantar a linha selecionada em 0,1s")
        self.btn_nudge_back.clicked.connect(lambda: self.nudge_selected(-0.1))
        self.btn_nudge_fwd = QPushButton("+0,1s")
        self.btn_nudge_fwd.setToolTip("Atrasar a linha selecionada em 0,1s")
        self.btn_nudge_fwd.clicked.connect(lambda: self.nudge_selected(0.1))
        self.btn_insert_line = QPushButton("Inserir linha")
        self.btn_insert_line.clicked.connect(self.insert_line)
        self.btn_delete_line = QPushButton("Apagar linha")
        self.btn_delete_line.clicked.connect(self.delete_line)
        for btn in (self.btn_nudge_back, self.btn_nudge_fwd,
                    self.btn_insert_line, self.btn_delete_line):
            row.addWidget(btn)
        box.addLayout(row)
        return panel

    def _fill_screens(self):
        self.combo_screen.clear()
        for i, screen in enumerate(QGuiApplication.screens()):
            geo = screen.geometry()
            self.combo_screen.addItem(
                f"Tela {i + 1} — {geo.width()}×{geo.height()} ({screen.name()})", i)
        if self.combo_screen.count() > 1:
            self.combo_screen.setCurrentIndex(1)  # prefere a segunda tela (telão)

    # ---------------------------------------------------------- configurações
    def _apply_settings(self):
        s = self.settings
        if isinstance(s.get("font_px"), int):
            self.slider_font.setValue(max(24, min(90, s["font_px"])))
        if s.get("color") in COLORS:
            self.combo_color.setCurrentText(s["color"])
        if isinstance(s.get("volume"), int):
            self.slider_volume.setValue(max(0, min(100, s["volume"])))
            self.audio_out.setVolume(self.slider_volume.value() / 100.0)
        if s.get("export_res") in ("1920×1080", "1280×720"):
            self.combo_export_res.setCurrentText(s["export_res"])
        if s.get("resolution") in ("Proporcional", "1 batida", "2 batidas",
                                   "Compasso (4 batidas)"):
            self.combo_resolution.setCurrentText(s["resolution"])
        for i in range(self.combo_model.count()):
            if self.combo_model.itemData(i) == s.get("whisper_model"):
                self.combo_model.setCurrentIndex(i)
        for i in range(self.combo_language.count()):
            if self.combo_language.itemData(i) == s.get("whisper_language"):
                self.combo_language.setCurrentIndex(i)
        if isinstance(s.get("karaoke"), bool):
            self.chk_karaoke.setChecked(s["karaoke"])

    def _persist_settings(self):
        self.settings.update({
            "font_px": self.slider_font.value(),
            "color": self.combo_color.currentText(),
            "volume": self.slider_volume.value(),
            "export_res": self.combo_export_res.currentText(),
            "resolution": self.combo_resolution.currentText(),
            "whisper_model": self.combo_model.currentData(),
            "whisper_language": self.combo_language.currentData(),
            "karaoke": self.chk_karaoke.isChecked(),
            "maximized": self.isMaximized(),
        })
        save_settings(self.settings)

    def _last_folder(self) -> str:
        folder = self.settings.get("last_folder")
        if folder and os.path.isdir(folder):
            return folder
        return str(Path.home())

    def _remember_folder(self, path: str):
        folder = str(Path(path).parent)
        self.settings["last_folder"] = folder
        save_settings(self.settings)

    # ------------------------------------------------------------------ áudio
    def open_audio_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir áudio da música", self._last_folder(),
            "Áudio (*.mp3 *.wav *.ogg *.flac *.m4a);;Todos os arquivos (*)")
        if path:
            self.load_audio(path)

    def load_audio(self, path: str):
        self.audio_path = path
        self._remember_folder(path)
        self.lbl_audio.setText(Path(path).name)
        self.player.setSource(QUrl.fromLocalFile(path))
        self.position = 0.0
        self.samples = None
        self.beats = []
        self.bpm = 0.0
        self.lbl_bpm.setText("Batidas: analisando o áudio…")
        self.statusBar().showMessage(f"Áudio carregado: {Path(path).name}")
        self._start_decode(path)

    def _start_decode(self, path: str):
        """Decodifica o PCM para a análise de batidas (QAudioDecoder)."""
        try:
            if self._decoder is not None:
                self._decoder.stop()
            decoder = QAudioDecoder(self)
            fmt = QAudioFormat()
            fmt.setSampleRate(22050)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.Float)
            decoder.setAudioFormat(fmt)
            decoder.setSource(QUrl.fromLocalFile(path))
            self._decode_chunks = []
            self._decoder = decoder
            decoder.bufferReady.connect(self._on_decode_buffer)
            decoder.finished.connect(self._on_decode_finished)
            decoder.error.connect(self._on_decode_error)
            decoder.start()
        except Exception as exc:
            log_error("start_decode", exc)
            self.lbl_bpm.setText(
                "Batidas: não consegui decodificar o áudio — "
                "o Modo Timing manual continua funcionando.")

    def _on_decode_buffer(self):
        import numpy as np

        decoder = self._decoder
        if decoder is None:
            return
        while decoder.bufferAvailable():
            buf = decoder.read()
            fmt = buf.format()
            self.sample_rate = fmt.sampleRate()
            raw = bytes(buf.data())
            sample_format = fmt.sampleFormat()
            if sample_format == QAudioFormat.Float:
                data = np.frombuffer(raw, dtype=np.float32)
            elif sample_format == QAudioFormat.Int16:
                data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            elif sample_format == QAudioFormat.Int32:
                data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
            elif sample_format == QAudioFormat.UInt8:
                data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
            else:
                data = np.frombuffer(raw, dtype=np.float32)
            channels = max(1, fmt.channelCount())
            if channels > 1 and data.size >= channels:
                data = data[: data.size // channels * channels].reshape(-1, channels)
                data = data.mean(axis=1)
            self._decode_chunks.append(np.asarray(data, dtype=np.float32))

    def _on_decode_finished(self):
        import numpy as np

        if not self._decode_chunks:
            self.lbl_bpm.setText(
                "Batidas: decodificação vazia — o Modo Timing manual "
                "continua funcionando.")
            return
        self.samples = np.concatenate(self._decode_chunks)
        self._decode_chunks = []
        if not self.sample_rate:
            self.sample_rate = 22050
        if self.duration <= 0:
            self.duration = len(self.samples) / float(self.sample_rate)
        self._analysis_thread = BeatAnalysisThread(
            self.samples, self.sample_rate, self)
        self._analysis_thread.finished_ok.connect(self._on_beats_ready)
        self._analysis_thread.failed.connect(
            lambda msg: self.lbl_bpm.setText(
                f"Batidas: falha na análise ({msg}). "
                "O Modo Timing manual continua funcionando."))
        self._analysis_thread.start()

    def _on_decode_error(self, _error):
        self.lbl_bpm.setText(
            "Batidas: não consegui decodificar este áudio para análise — "
            "o Modo Timing manual continua funcionando.")
        self.statusBar().showMessage(
            "Não foi possível analisar as batidas deste arquivo; "
            "use o Modo Timing manual.")

    def _on_beats_ready(self, bpm: float, beats):
        self.bpm = float(bpm)
        self.beats = [float(b) for b in beats]
        self.lbl_bpm.setText(
            f"Batidas: {len(self.beats)} detectadas · andamento ≈ {self.bpm:.0f} BPM")
        self.statusBar().showMessage(
            f"Análise pronta: ≈ {self.bpm:.0f} BPM, {len(self.beats)} batidas. "
            "Use “Sincronizar por batidas” ou o Modo Timing.")

    # -------------------------------------------------------------- reprodução
    def toggle_play(self):
        if not self.audio_path:
            self.statusBar().showMessage("Abra primeiro o áudio da música.")
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def stop_playback(self):
        self.player.stop()
        self.position = 0.0

    def seek_seconds(self, seconds: float):
        seconds = max(0.0, float(seconds))
        if self.duration > 0:
            seconds = min(seconds, self.duration)
        self.position = seconds
        self.player.setPosition(int(seconds * 1000))
        self._refresh_views()

    def _seek_released(self):
        self._seeking = False
        if self.duration > 0:
            self.seek_seconds(self.slider_seek.value() / 1000.0 * self.duration)

    def _on_position(self, ms: int):
        self.position = ms / 1000.0

    def _on_duration(self, ms: int):
        if ms > 0:
            self.duration = ms / 1000.0

    def _on_play_state(self, state):
        self.btn_play.setText(
            "⏸ Pausar" if state == QMediaPlayer.PlayingState else "▶ Tocar")

    def _on_player_error(self, _error, message):
        if message:
            self.statusBar().showMessage(f"Erro no áudio: {message}")

    # ------------------------------------------------------------------- letra
    def open_txt_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir letra (.txt)", self._last_folder(),
            "Texto (*.txt);;Todos os arquivos (*)")
        if not path:
            return
        self._remember_folder(path)
        try:
            raw = Path(path).read_bytes()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("latin-1")
        except Exception as exc:
            log_error("open_txt", exc)
            QMessageBox.warning(self, "Letra", f"Não consegui ler o arquivo:\n{exc}")
            return
        self.txt_lyrics.setPlainText(text)
        self.apply_lyrics()

    def open_pdf_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir letra (.pdf)", self._last_folder(),
            "PDF (*.pdf);;Todos os arquivos (*)")
        if not path:
            return
        self._remember_folder(path)
        try:
            from PySide6.QtPdf import QPdfDocument

            doc = QPdfDocument(self)
            if doc.load(path) != QPdfDocument.Error.None_:
                raise RuntimeError("o arquivo não pôde ser aberto como PDF")
            pages = []
            for page in range(doc.pageCount()):
                selection = doc.getAllText(page)
                pages.append(selection.text() if selection else "")
            text = "\n".join(pages).strip()
            if not text:
                raise RuntimeError(
                    "não encontrei texto neste PDF (pode ser uma imagem escaneada)")
        except Exception as exc:
            log_error("open_pdf", exc)
            QMessageBox.warning(self, "Letra", f"Não consegui ler o PDF:\n{exc}")
            return
        self.txt_lyrics.setPlainText(text)
        self.apply_lyrics()

    def apply_lyrics(self):
        text = self.txt_lyrics.toPlainText()
        if not text.strip():
            self.statusBar().showMessage("Cole ou abra a letra antes de aplicar.")
            return
        self.model.set_text(text)
        self.timing_index = 0
        self.current_row = -1
        self._rebuild_table()
        self.statusBar().showMessage(
            f"Letra aplicada: {len(self.model.lines)} linhas. "
            "Agora sincronize pelo Modo Timing ou pelas batidas.")
        self._refresh_views()

    # ------------------------------------------------------------------ tabela
    def _rebuild_table(self):
        self._updating_table = True
        try:
            self.table.setRowCount(len(self.model.lines))
            for i, line in enumerate(self.model.lines):
                num = QTableWidgetItem(str(i + 1))
                num.setFlags(num.flags() & ~Qt.ItemIsEditable)
                num.setTextAlignment(Qt.AlignCenter)
                tempo = QTableWidgetItem(
                    fmt_time(line.time, millis=True) if line.time is not None else "")
                tempo.setTextAlignment(Qt.AlignCenter)
                letra = QTableWidgetItem(line.text)
                self.table.setItem(i, 0, num)
                self.table.setItem(i, 1, tempo)
                self.table.setItem(i, 2, letra)
        finally:
            self._updating_table = False

    def _refresh_table_times(self):
        self._updating_table = True
        try:
            for i, line in enumerate(self.model.lines):
                item = self.table.item(i, 1)
                if item is not None:
                    item.setText(fmt_time(line.time, millis=True)
                                 if line.time is not None else "")
        finally:
            self._updating_table = False

    def _table_clicked(self, row: int, _col: int):
        self.timing_index = row
        if 0 <= row < len(self.model.lines):
            t = self.model.lines[row].time
            if t is not None and self.audio_path:
                self.seek_seconds(t)

    def _table_item_changed(self, item: QTableWidgetItem):
        if self._updating_table:
            return
        row, col = item.row(), item.column()
        if not (0 <= row < len(self.model.lines)):
            return
        if col == 2:
            # Texto editado: os tempos palavra a palavra não valem mais
            self.model.lines[row].text = item.text()
            self.model.lines[row].words = None
        elif col == 1:
            value = parse_time(item.text())
            self.model.lines[row].set_time(value)
            self._updating_table = True
            item.setText(fmt_time(value, millis=True) if value is not None else "")
            self._updating_table = False
        self._refresh_views()

    def selected_row(self) -> int:
        row = self.table.currentRow()
        return row if row >= 0 else self.timing_index

    def nudge_selected(self, delta: float):
        row = self.selected_row()
        self.model.nudge(row, delta)
        self._refresh_table_times()
        self._refresh_views()

    def insert_line(self):
        row = self.model.insert_after(self.selected_row())
        self._rebuild_table()
        self.table.selectRow(row)
        self.timing_index = row

    def delete_line(self):
        row = self.selected_row()
        self.model.delete(row)
        self._rebuild_table()
        if self.model.lines:
            self.table.selectRow(min(row, len(self.model.lines) - 1))

    # ------------------------------------------------------- timing / batidas
    def set_timing_mode(self, enabled: bool):
        self.timing_mode = enabled
        if enabled:
            if not self.model.lines:
                self.statusBar().showMessage(
                    "Modo Timing ligado, mas ainda não há letra aplicada.")
            else:
                # Começa na primeira linha sem tempo (ou na selecionada)
                pending = [i for i, ln in enumerate(self.model.lines)
                           if ln.time is None]
                self.timing_index = pending[0] if pending else self.selected_row()
                self.table.selectRow(self.timing_index)
                self.statusBar().showMessage(
                    "Modo Timing: toque a música e aperte Espaço no começo "
                    "de cada linha. Backspace volta uma linha.")
        else:
            self.statusBar().showMessage("Modo Timing desligado.")

    def mark_line(self):
        if not self.model.lines:
            self.statusBar().showMessage("Aplique a letra antes de marcar linhas.")
            return
        idx = self.timing_index
        self.timing_index = self.model.stamp(idx, self.position)
        self._refresh_table_times()
        self.table.selectRow(self.timing_index)
        self.table.scrollToItem(self.table.item(self.timing_index, 0))
        if idx >= len(self.model.lines) - 1:
            self.statusBar().showMessage(
                "Última linha marcada. Confira os tempos na tabela — "
                "dá para ajustar com −0,1s / +0,1s.")
        self._refresh_views()

    def timing_back(self):
        self.timing_index = max(0, self.timing_index - 1)
        self.table.selectRow(self.timing_index)
        t = self.model.lines[self.timing_index].time \
            if self.model.lines else None
        if t is not None:
            self.seek_seconds(max(0.0, t - 1.0))

    def set_start_offset(self):
        self.start_offset = self.position
        self.lbl_start.setText(
            f"Início da letra: {fmt_time(self.start_offset, millis=True)} "
            "(posição marcada)")
        self.statusBar().showMessage(
            f"Início da letra definido em {fmt_time(self.start_offset)}.")

    def auto_sync_beats(self):
        if not self.model.lines:
            self.statusBar().showMessage("Aplique a letra antes de sincronizar.")
            return
        if not self.audio_path:
            self.statusBar().showMessage("Abra o áudio antes de sincronizar.")
            return
        if not self.beats:
            QMessageBox.information(
                self, "Sincronizar por batidas",
                "Ainda não tenho batidas detectadas para este áudio.\n\n"
                "Espere a análise terminar ou use o Modo Timing manual "
                "(Espaço no começo de cada linha).")
            return
        mode_map = {"Proporcional": "proporcional", "1 batida": "1",
                    "2 batidas": "2", "Compasso (4 batidas)": "4"}
        mode = mode_map.get(self.combo_resolution.currentText(), "proporcional")
        start = self.start_offset if self.start_offset is not None \
            else float(self.beats[0])
        times = assign_lines_to_beats(
            self.model.texts(), self.beats, start, mode,
            duration=self.duration if self.duration > 0 else None)
        for line, t in zip(self.model.lines, times):
            line.set_time(float(t))
        self._refresh_table_times()
        self.statusBar().showMessage(
            f"Letra sincronizada por batidas (≈ {self.bpm:.0f} BPM, "
            f"início em {fmt_time(start)}). Ajuste fino na tabela, se precisar.")
        self._refresh_views()

    # ------------------------------------------------------- transcrição (IA)
    def start_transcription(self, pipeline: bool = False):
        if self._transcribe_thread is not None \
                and self._transcribe_thread.isRunning():
            self.statusBar().showMessage("A transcrição já está rodando…")
            return
        if not self.audio_path:
            QMessageBox.information(
                self, "Transcrever letra (IA)",
                "Abra primeiro o áudio da música — é dele que a letra "
                "será transcrita.")
            return
        if self.model.lines:
            answer = QMessageBox.question(
                self, "Transcrever letra (IA)",
                "Já existe uma letra na tabela. A transcrição vai "
                "substituir as linhas atuais pelas frases reconhecidas "
                "no áudio.\n\nContinuar?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self._transcribe_pipeline = pipeline
        self._persist_settings()
        thread = TranscribeThread(
            self.audio_path,
            self.combo_model.currentData(),
            self.combo_language.currentData(),
            parent=self)
        self._transcribe_thread = thread

        dialog = QProgressDialog("Preparando a transcrição…", "Cancelar",
                                 0, 100, self)
        dialog.setWindowTitle("Transcrever letra (IA)")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)

        def on_progress(percent, message):
            dialog.setLabelText(message)
            dialog.setValue(percent)
            self.statusBar().showMessage(message)

        def finish():
            dialog.close()
            self.btn_transcribe.setEnabled(True)
            self.btn_transcribe_mp4.setEnabled(True)

        thread.progress.connect(on_progress)
        dialog.canceled.connect(thread.cancel)
        thread.finished_ok.connect(
            lambda lines, language: (finish(),
                                     self._on_transcription_done(lines, language)))
        thread.failed.connect(
            lambda msg: (finish(),
                         QMessageBox.warning(
                             self, "Transcrever letra (IA)", msg)))
        thread.cancelled.connect(
            lambda: (finish(),
                     self.statusBar().showMessage("Transcrição cancelada.")))
        self.btn_transcribe.setEnabled(False)
        self.btn_transcribe_mp4.setEnabled(False)
        thread.start()
        dialog.show()

    def _on_transcription_done(self, lines_data, language: str):
        pipeline = self._transcribe_pipeline
        self._transcribe_pipeline = False
        if not lines_data:
            QMessageBox.warning(
                self, "Transcrever letra (IA)",
                "Não consegui reconhecer letra neste áudio.\n\n"
                "Pode ser um trecho instrumental, o canto muito baixo "
                "na mixagem ou o idioma escolhido não ser o da música. "
                "Tente o modelo “Melhor p/ canto (medium)” ou confira "
                "o idioma. A letra atual foi mantida.")
            self.statusBar().showMessage(
                "Transcrição sem resultado — letra atual mantida.")
            return
        self.model.lines = [
            LyricLine(d["text"], d["time"], d.get("words"))
            for d in lines_data
        ]
        self.txt_lyrics.setPlainText("\n".join(self.model.texts()))
        self.timing_index = 0
        self.current_row = -1
        self._rebuild_table()
        language_name = LANGUAGE_NAMES.get(language, language or "—")
        self.statusBar().showMessage(
            f"Letra transcrita: {len(self.model.lines)} frases "
            f"(idioma: {language_name}). Pause e corrija na tabela o "
            "que precisar — clique numa linha para ouvir o trecho.")
        self._refresh_views()
        if pipeline:
            self._export_after_transcription()

    def _export_after_transcription(self):
        """Pipeline: gera o MP4 direto, ao lado do áudio, sem revisar."""
        if find_ffmpeg() is None:
            QMessageBox.warning(
                self, "Transcrever e gerar MP4",
                "A letra foi transcrita, mas não encontrei o ffmpeg "
                "para gerar o MP4.\n\n"
                "Instale com:  pip install imageio-ffmpeg\n"
                "e use o botão Exportar MP4…")
            return
        audio = Path(self.audio_path)
        out_path = str(audio.parent / (audio.stem + "_TP.mp4"))
        self.statusBar().showMessage(
            f"Letra transcrita — gerando o MP4 em {out_path}…")
        self._start_export(out_path)

    # ------------------------------------------------------------------- telão
    def open_telao(self):
        screens = QGuiApplication.screens()
        idx = self.combo_screen.currentData()
        if idx is None or not (0 <= idx < len(screens)):
            idx = 0
        screen = screens[idx]
        if self.telao is None:
            self.telao = TelaoWindow()
            self.telao.closed.connect(self._on_telao_closed)
        self.telao.setGeometry(screen.geometry())
        self.telao.showFullScreen()
        self.telao.raise_()
        self.statusBar().showMessage(
            f"Telão aberto na tela {idx + 1}. Esc no telão fecha.")
        self._refresh_views()

    def close_telao(self):
        if self.telao is not None and self.telao.isVisible():
            self.telao.close()

    def _on_telao_closed(self):
        self.statusBar().showMessage("Telão fechado.")

    def toggle_telao(self):
        if self.telao is not None and self.telao.isVisible():
            self.close_telao()
        else:
            self.open_telao()

    # -------------------------------------------------------------- exportação
    def export_mp4_dialog(self):
        if not self.audio_path:
            QMessageBox.information(self, "Exportar MP4",
                                    "Abra o áudio da música primeiro.")
            return
        if not self.model.lines or all(ln.time is None for ln in self.model.lines):
            QMessageBox.information(
                self, "Exportar MP4",
                "Sincronize a letra antes de exportar "
                "(Modo Timing ou Sincronizar por batidas).")
            return
        if find_ffmpeg() is None:
            QMessageBox.warning(
                self, "Exportar MP4",
                "Não encontrei o ffmpeg para gerar o MP4.\n\n"
                "Instale com:  pip install imageio-ffmpeg\n"
                "ou instale o ffmpeg no sistema e tente de novo.")
            return
        suggested = str(Path(self._last_folder()) /
                        (Path(self.audio_path).stem + "_TP.mp4"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar vídeo MP4 do teleprompter", suggested,
            "Vídeo MP4 (*.mp4)")
        if not path:
            return
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        self._remember_folder(path)
        self._start_export(path)

    def _start_export(self, path: str):
        """Inicia a exportação MP4 para `path` com as opções atuais."""
        width, height = (1920, 1080) \
            if self.combo_export_res.currentText() == "1920×1080" else (1280, 720)
        duration = self.duration
        if duration <= 0 and self.samples is not None and self.sample_rate:
            duration = len(self.samples) / float(self.sample_rate)
        if duration <= 0:
            QMessageBox.warning(self, "Exportar MP4",
                                "Não consegui saber a duração do áudio.")
            return
        font_px = int(self.slider_font.value() * height / 720.0)
        title = Path(self.audio_path).stem
        thread = ExportThread(
            path, self.audio_path, self.model.texts(), self.model.times(),
            duration, width, height, font_px,
            COLORS[self.combo_color.currentText()], title, fps=30,
            words_list=self.model.words_list(),
            karaoke=self.chk_karaoke.isChecked(), parent=self)
        self._export_thread = thread

        dialog = QProgressDialog("Gerando o MP4…", "Cancelar", 0, 100, self)
        dialog.setWindowTitle("Exportar MP4")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        thread.progress.connect(
            lambda done, total: dialog.setValue(int(100 * done / max(1, total))))
        dialog.canceled.connect(thread.cancel)
        thread.finished_ok.connect(
            lambda p: (dialog.close(),
                       QMessageBox.information(
                           self, "Exportar MP4", f"Vídeo gerado:\n{p}"),
                       self.statusBar().showMessage(f"MP4 exportado: {p}")))
        thread.failed.connect(
            lambda msg: (dialog.close(),
                         QMessageBox.warning(self, "Exportar MP4", msg)))
        thread.cancelled.connect(
            lambda: (dialog.close(),
                     self.statusBar().showMessage("Exportação cancelada.")))
        thread.start()
        dialog.show()

    # ----------------------------------------------------------------- projeto
    def save_project_dialog(self):
        suggested = str(Path(self._last_folder()) / "projeto_tp.json")
        path, _ = QFileDialog.getSaveFileName(
            self, "Salvar projeto", suggested, "Projeto TP (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        data = {
            "app": APP_NAME,
            "version": APP_VERSION,
            "audio_path": self.audio_path,
            "lines": [ln.to_dict() for ln in self.model.lines],
            "font_px": self.slider_font.value(),
            "color": self.combo_color.currentText(),
            "start_offset": self.start_offset,
            "bpm": self.bpm,
        }
        try:
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
            self._remember_folder(path)
            self.statusBar().showMessage(f"Projeto salvo: {path}")
        except Exception as exc:
            log_error("save_project", exc)
            QMessageBox.warning(self, "Projeto", f"Não consegui salvar:\n{exc}")

    def open_project_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir projeto", self._last_folder(), "Projeto TP (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            log_error("open_project", exc)
            QMessageBox.warning(self, "Projeto", f"Não consegui abrir:\n{exc}")
            return
        self._remember_folder(path)
        self.model.lines = [LyricLine.from_dict(d)
                            for d in data.get("lines", [])]
        self.txt_lyrics.setPlainText("\n".join(self.model.texts()))
        if isinstance(data.get("font_px"), int):
            self.slider_font.setValue(max(24, min(90, data["font_px"])))
        if data.get("color") in COLORS:
            self.combo_color.setCurrentText(data["color"])
        self.start_offset = data.get("start_offset")
        if self.start_offset is not None:
            self.lbl_start.setText(
                f"Início da letra: {fmt_time(self.start_offset, millis=True)} "
                "(do projeto)")
        self._rebuild_table()
        audio = data.get("audio_path")
        if audio and os.path.isfile(audio):
            self.load_audio(audio)
        elif audio:
            self.statusBar().showMessage(
                "Projeto aberto, mas o áudio não foi encontrado em "
                f"{audio} — abra o áudio manualmente.")
        else:
            self.statusBar().showMessage("Projeto aberto.")
        self._refresh_views()

    # ------------------------------------------------------------ atualização
    def _refresh_views(self):
        texts = self.model.texts()
        times = self.model.times()
        words_list = self.model.words_list()
        karaoke = self.chk_karaoke.isChecked()
        font_px = self.slider_font.value()
        color = COLORS[self.combo_color.currentText()]
        title = Path(self.audio_path).stem if self.audio_path else ""
        self.preview.set_state(texts, times, self.position, self.duration,
                               font_px, color, title,
                               words_list=words_list, karaoke=karaoke)
        if self.telao is not None and self.telao.isVisible():
            # No telão a fonte escala com a altura da tela
            telao_font = int(font_px * max(1.0, self.telao.height() / 720.0))
            self.telao.view.set_state(texts, times, self.position,
                                      self.duration, telao_font, color, title,
                                      words_list=words_list, karaoke=karaoke)
        self.beats_strip.set_data(self.beats, times, self.duration, self.position)
        self.lbl_time.setText(
            f"{fmt_time(self.position)} / {fmt_time(self.duration)}")
        if not self._seeking and self.duration > 0:
            self.slider_seek.setValue(
                int(1000 * min(1.0, self.position / self.duration)))
        # Destaca a linha atual na tabela
        current = self.model.current_index_at(self.position)
        if current != self.current_row:
            self.current_row = current
            self._highlight_current_row(current)

    def _highlight_current_row(self, current: int):
        self._updating_table = True
        try:
            for row in range(self.table.rowCount()):
                bg = QColor("#1d5c34") if row == current else QColor("#0d1119")
                for col in range(3):
                    item = self.table.item(row, col)
                    if item is not None:
                        item.setBackground(bg)
            if current >= 0:
                item = self.table.item(current, 0)
                if item is not None:
                    self.table.scrollToItem(item, QAbstractItemView.PositionAtCenter)
        finally:
            self._updating_table = False

    # ------------------------------------------------------------------ teclas
    def keyPressEvent(self, event):
        focus = QApplication.focusWidget()
        editing = isinstance(focus, (QLineEdit, QPlainTextEdit)) or \
            (isinstance(focus, QTableWidget) and focus.state() ==
             QAbstractItemView.EditingState)
        if editing:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key_Space:
            if self.timing_mode:
                self.mark_line()
            else:
                self.toggle_play()
        elif key == Qt.Key_Backspace and self.timing_mode:
            self.timing_back()
        elif key == Qt.Key_Left:
            self.seek_seconds(self.position - 5)
        elif key == Qt.Key_Right:
            self.seek_seconds(self.position + 5)
        elif key == Qt.Key_Up:
            self._goto_line(self.selected_row() - 1)
        elif key == Qt.Key_Down:
            self._goto_line(self.selected_row() + 1)
        elif key == Qt.Key_R:
            self.seek_seconds(0)
        elif key == Qt.Key_F11:
            self.toggle_telao()
        elif key == Qt.Key_Escape:
            self.close_telao()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _goto_line(self, row: int):
        if not self.model.lines:
            return
        row = max(0, min(row, len(self.model.lines) - 1))
        self.table.selectRow(row)
        self.timing_index = row
        t = self.model.lines[row].time
        if t is not None and self.audio_path:
            self.seek_seconds(t)

    def closeEvent(self, event):
        self._persist_settings()
        self.close_telao()
        super().closeEvent(event)


def main() -> int:
    if "--versao" in sys.argv[1:]:
        print(f"A Media Presenter TP {APP_VERSION}")
        return 0
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    logo = find_logo()
    if logo is not None:
        app.setWindowIcon(QIcon(str(logo)))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
