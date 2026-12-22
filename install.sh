#!/usr/bin/env bash
# STROYPROEKT — установка (Linux/macOS), устойчивая к медленной сети.
set -e
cd "$(dirname "$0")"
echo "=== STROYPROEKT — установка ==="
command -v python3 >/dev/null 2>&1 || { echo "Python 3 не найден"; exit 1; }
python3 -B scripts/check_install.py --python
export PIP_DEFAULT_TIMEOUT=120

DATA="${PMOOS_DATA_DIR:-$HOME/.pmoos-rag}"
mkdir -p "$DATA"
export PIP_CACHE_DIR="$DATA/pip-cache"
VENV="$DATA/venv"
echo "[env] общий venv в папке данных: $VENV"
echo "[env] новые версии приложения переиспользуют его — повторно ничего не качается"
if [ ! -f "$VENV/bin/activate" ]; then python3 -m venv "$VENV"; fi
source "$VENV/bin/activate"
if ! (python -B scripts/check_install.py && python -m pip check); then
python -m pip install --upgrade pip --timeout 120 --retries 10

echo "[torch] CPU-сборка (универсально, работает на любом компьютере; GPU — см. README)..."
pip install torch==2.6.0 --timeout 180 --retries 10

echo "[deps] попытка 1: индекс по умолчанию (fail-fast)..."
if ! pip install --prefer-binary --timeout 60 --retries 2 -r requirements.txt; then
  echo "[deps] индекс по умолчанию нестабилен — переключаюсь на зеркало..."
  export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
  pip install --prefer-binary --timeout 120 --retries 10 -r requirements.txt
fi
fi
python -B scripts/check_install.py --launch
python -m pip check

cp -f .env.example "$DATA/.env.example"
if [ ! -f "$DATA/.env" ]; then
  if [ -f .env ]; then cp .env "$DATA/.env"; echo "[keys] перенесён старый .env из папки приложения";
  else cp .env.example "$DATA/.env"; fi
fi
echo "[keys] файл ключей: $DATA/.env"

echo "[models] скачивание моделей ИИ (bge-m3 + reranker, ~3.4 ГБ) и самопроверка..."
python setup_models.py --with-ocr --skip-download || python setup_models.py --with-ocr

python -c "import numpy; print('NumPy:', numpy.__version__)"
python -c "import torch; print('CUDA:', torch.cuda.is_available())"
echo "Готово. Запуск: ./run.sh"
