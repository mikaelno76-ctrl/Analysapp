#!/bin/bash
# Installerar allt som pi_bridge behöver på Raspberry Pi 5 + Hailo-8.
# Kör från mappen pi/:   ./setup_pi.sh
# Går att köra flera gånger – redan gjorda steg hoppas över.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
grön() { echo -e "\n\033[1;32m== $*\033[0m"; }
gul()  { echo -e "\033[1;33m!! $*\033[0m"; }

grön "1/6 Systempaket"
sudo apt update
sudo apt install -y adb python3-venv python3-pip v4l-utils curl \
    v4l2loopback-dkms "linux-headers-$(uname -r)" || sudo apt install -y v4l2loopback-dkms
if ! python3 -c "import hailo_platform" 2>/dev/null; then
    gul "hailo_platform saknas – installerar hailo-all (kräver omstart efteråt)"
    sudo apt install -y hailo-all
fi

grön "2/6 Python-miljö (.venv, ser Hailos systempaket)"
[ -d .venv ] || python3 -m venv --system-site-packages .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q
.venv/bin/pip install -r requirements-audio.txt -q \
    || gul "Ljudpaketen gick inte att installera – bild fungerar, men inte tal och röst"

grön "3/6 AI-modeller"
mkdir -p models
hämta() {  # hämta <fil> <url>
    if [ -s "models/$1" ]; then echo "  $1 finns redan"; return 0; fi
    echo "  hämtar $1"
    curl -fsSL -o "models/$1.tmp" "$2" && mv "models/$1.tmp" "models/$1"
}
hämta face_detection_yunet_2023mar.onnx \
    https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
hämta emotion-ferplus-8.onnx \
    https://github.com/onnx/models/raw/main/validated/vision/body_analysis/emotion_ferplus/model/emotion-ferplus-8.onnx

hämta face_recognition_sface_2021dec.onnx \
    https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx
hämta voxceleb_resnet34_LM.onnx \
    https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx

# Har hailo-rpi5-examples redan laddat ner ansiktsmodellen? Återanvänd den.
for EX in "$HOME/hailo-rpi5-examples/resources" "$HOME/hailo-apps-infra/resources" /usr/local/hailo/resources/models/hailo8; do
    for HEF in scrfd_2.5g.hef arcface_mobilefacenet.hef; do
        if [ ! -s "models/$HEF" ] && [ -s "$EX/$HEF" ]; then
            cp "$EX/$HEF" models/ && echo "  $HEF kopierad från $EX"
        fi
    done
done
# Annars: hämta de som passar HailoRT-versionen på Pi:n.
hämta_hef() {   # hämta_hef <fil>
    [ -s "models/$1" ] && return 0
    for V in $ZOO v2.13.0 v2.14.0 v2.15.0 v2.16.0; do
        URL="https://hailo-model-zoo.s3.eu-west-2.amazonaws.com/ModelZoo/Compiled/$V/hailo8/$1"
        if curl -fsSL -o "models/$1.tmp" "$URL" && hailortcli parse-hef "models/$1.tmp" >/dev/null 2>&1; then
            mv "models/$1.tmp" "models/$1"; echo "  $1 ($V) fungerar"; return 0
        fi
        rm -f "models/$1.tmp"
    done
    gul "Fick inte $1 att fungera – pi_bridge använder processorn för det steget"
}
HRT=$(hailortcli --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+' | head -1 || true)
case "$HRT" in
    4.17) ZOO="v2.11.0" ;; 4.18) ZOO="v2.12.0" ;; 4.19|4.20) ZOO="v2.13.0" ;;
    4.21) ZOO="v2.15.0" ;; 4.22) ZOO="v2.16.0" ;; 4.23) ZOO="v2.17.0" ;; *) ZOO="v2.13.0" ;;
esac
hämta_hef arcface_mobilefacenet.hef
if [ ! -s models/scrfd_2.5g.hef ]; then
    HRT=$(hailortcli --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+' | head -1 || true)
    case "$HRT" in
        4.17) ZOO="v2.11.0" ;; 4.18) ZOO="v2.12.0" ;; 4.19|4.20) ZOO="v2.13.0" ;;
        4.21) ZOO="v2.15.0" ;; 4.22) ZOO="v2.16.0" ;; 4.23) ZOO="v2.17.0" ;; *) ZOO="v2.13.0" ;;
    esac
    echo "  HailoRT $HRT → Model Zoo $ZOO"
    for V in $ZOO v2.13.0 v2.14.0 v2.15.0 v2.16.0; do
        URL="https://hailo-model-zoo.s3.eu-west-2.amazonaws.com/ModelZoo/Compiled/$V/hailo8/scrfd_2.5g.hef"
        if curl -fsSL -o models/scrfd_2.5g.hef.tmp "$URL" && \
           hailortcli parse-hef models/scrfd_2.5g.hef.tmp >/dev/null 2>&1; then
            mv models/scrfd_2.5g.hef.tmp models/scrfd_2.5g.hef
            echo "  scrfd_2.5g.hef ($V) fungerar"
            break
        fi
        rm -f models/scrfd_2.5g.hef.tmp
        echo "  $V passade inte, provar nästa"
    done
    [ -s models/scrfd_2.5g.hef ] || gul "Fick ingen Hailo-modell att fungera – pi_bridge kör då på CPU"
fi

# Svensk tal-till-text (KB-Whisper) laddas ner en gång till ~/.cache/huggingface
if .venv/bin/python -c "import faster_whisper" 2>/dev/null; then
    echo "  hämtar KB-Whisper (svensk tal-till-text, ~150 MB första gången)"
    .venv/bin/python -c "from faster_whisper import WhisperModel; WhisperModel('KBLab/kb-whisper-base', device='cpu', compute_type='int8')" \
        >/dev/null 2>&1 && echo "  KB-Whisper klar" || gul "KB-Whisper gick inte att hämta nu – försöker igen när pi_bridge startar"
fi

grön "4/6 Virtuell kamera för telefonen (v4l2loopback på /dev/video10)"
echo "options v4l2loopback video_nr=10 card_label=scrcpy exclusive_caps=1" | sudo tee /etc/modprobe.d/v4l2loopback.conf >/dev/null
echo "v4l2loopback" | sudo tee /etc/modules-load.d/v4l2loopback.conf >/dev/null
if [ ! -e /dev/video10 ]; then
    sudo modprobe v4l2loopback video_nr=10 card_label=scrcpy exclusive_caps=1 2>/dev/null \
        || gul "v4l2loopback laddades inte nu – fungerar efter omstart"
fi

grön "5/6 scrcpy (telefonens kamera, kräver version 2.2+)"
scrcpy_ok() { command -v scrcpy >/dev/null && \
    scrcpy --version 2>/dev/null | head -1 | awk '{split($2,v,"."); exit !(v[1]>2 || (v[1]==2 && v[2]>=2))}'; }
if ! scrcpy_ok; then sudo apt install -y scrcpy 2>/dev/null || true; fi
if ! scrcpy_ok; then
    echo "  apt-versionen saknas eller är för gammal – bygger scrcpy från källkod (några minuter)"
    sudo apt install -y ffmpeg wget gcc git pkg-config meson ninja-build cmake \
        libavcodec-dev libavdevice-dev libavformat-dev libavutil-dev \
        libswresample-dev libusb-1.0-0 libusb-1.0-0-dev || true
    # Nya scrcpy (4.0+) kräver SDL3. Finns den inte i apt bygger vi sista SDL2-versionen.
    if sudo apt install -y libsdl3-dev 2>/dev/null; then
        TAG=""
    else
        sudo apt install -y libsdl2-dev
        TAG="--branch v3.3.4"
    fi
    rm -rf /tmp/scrcpy && git clone --depth 1 $TAG https://github.com/Genymobile/scrcpy /tmp/scrcpy
    (cd /tmp/scrcpy && ./install_release.sh) \
        || gul "scrcpy gick inte att bygga – telefonkameran fungerar inte än, men allt annat gör det"
fi
scrcpy --version 2>/dev/null | head -1 || true

grön "6/6 Tjänster som startar automatiskt"
# Den gamla udev-regeln startar adb som root, vilket krockar med adb-reverse-tjänsten
# (två adb-servrar slåss om samma port). Vi flyttar undan den – tjänsten gör samma jobb.
if [ -f /etc/udev/rules.d/99-adb-reverse.rules ]; then
    sudo mv /etc/udev/rules.d/99-adb-reverse.rules "$DIR/99-adb-reverse.rules.backup"
    sudo udevadm control --reload-rules
    echo "  gammal udev-regel flyttad till $DIR/99-adb-reverse.rules.backup"
    sudo adb kill-server 2>/dev/null || true
fi
# Plats för API-nycklar till moln-AI (läses bara av pi-bridge, ingen annan kan läsa den)
if [ ! -f secrets.env ]; then
    cp secrets.env.example secrets.env
    chmod 600 secrets.env
    echo "  skapade secrets.env – lägg in dina API-nycklar där (nano secrets.env)"
fi
for f in systemd/*.service; do
    sed -e "s|@USER@|$USER|g" -e "s|@DIR@|$DIR|g" "$f" | sudo tee "/etc/systemd/system/$(basename "$f")" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable adb-reverse.service pi-bridge.service
sudo systemctl restart adb-reverse.service pi-bridge.service   # restart: byt ut ev. gammal version som redan kör
sleep 8   # Hailo-modellen laddas vid start
curl -s http://127.0.0.1:8000/status && echo
grön "Klart! Loggar: journalctl -u pi-bridge -f"
