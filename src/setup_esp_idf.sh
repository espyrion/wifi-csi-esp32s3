#!/usr/bin/env bash
# Запуск ESP-IDF вне ~/wifi-csi/.venv.
#
# Проблема: при активном venv python3 в PATH — это интерпретатор venv, и
# export.sh / idf_tools.py ругаются «called from a virtual environment».
# Скрипт снимает VIRTUAL_ENV/PYTHONHOME и вычищает из PATH каталоги venv,
# после чего подключает окружение ESP-IDF.
#
# Использовать только через source, иначе переменные не переживут вызов:
#     source src/setup_esp_idf.sh
#     idf.py -C ~/esp/esp-csi/examples/get-started/csi_recv build
set -u

unset VIRTUAL_ENV PYTHONHOME PYTHONPATH

# Выбрасываем из PATH всё, что похоже на python-окружение (venv, conda, hermes).
_clean_path=""
IFS=':' read -r -a _parts <<< "$PATH"
for _p in "${_parts[@]}"; do
    case "$_p" in
        */.venv/*|*/venv/*|*/environments/*|*/.conda/*|*miniconda*|*anaconda*) continue ;;
    esac
    _clean_path="${_clean_path:+$_clean_path:}$_p"
done
PATH="$_clean_path"
export PATH
unset _clean_path _parts _p

IDF_PATH="${IDF_PATH:-$HOME/esp/esp-idf}"
export IDF_PATH
if [ ! -f "$IDF_PATH/export.sh" ]; then
    echo "setup_esp_idf.sh: не найден $IDF_PATH/export.sh" >&2
    return 1 2>/dev/null || exit 1
fi

# export.sh печатает баннер в stdout — глушим, чтобы не мешать разбору вывода.
. "$IDF_PATH/export.sh" >/dev/null 2>&1
