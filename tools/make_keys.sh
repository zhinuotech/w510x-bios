#!/bin/bash
# 生成这个项目自己的签名密钥对（RSA-2048）。仓库里不带密钥，第一次使用前必须自己生成，见 keys/README.md。
#
# 用法: tools/make_keys.sh
# 产物（放在仓库根目录，已被 .gitignore 排除）:
#   w510_own_rsa.pem   私钥（权限 600）: tools/make_update.py 用它给升级包签名。务必备份，丢了就不能再自签升级
#   w510_own_pub.pem   公钥（权限 644）: 模数由 tools/build_121.py 写进固件两个 Bank 的公钥位置
set -euo pipefail
cd "$(dirname "$0")/.."
RSA=w510_own_rsa.pem
PUB=w510_own_pub.pem

for f in "$RSA" "$PUB"; do
    if [[ -e $f ]]; then
        echo "$f 已存在，不覆盖。要换密钥请先把旧文件移走（换密钥后固件要重新写入新的公钥）。" >&2
        exit 1
    fi
done
command -v openssl >/dev/null || { echo "缺少 openssl 命令，请先安装" >&2; exit 1; }

(umask 077; openssl genrsa -out "$RSA" 2048 2>/dev/null)
openssl rsa -in "$RSA" -pubout -out "$PUB" 2>/dev/null
chmod 600 "$RSA"
chmod 644 "$PUB"

# 和 make_update.py / verify_image.py 取模数的方式一致，顺便确认两份文件配对
mod=$(openssl rsa -pubin -in "$PUB" -noout -modulus | sed 's/^Modulus=//')
priv_mod=$(openssl rsa -in "$RSA" -noout -modulus | sed 's/^Modulus=//')
if [[ -z $mod || $mod != "$priv_mod" ]]; then
    echo "生成的密钥对不自洽，请删除 $RSA 和 $PUB 后重试" >&2
    exit 1
fi

echo "已生成 $RSA（私钥，请立即离线备份）和 $PUB（公钥）"
echo "公钥模数（前 16 个十六进制字符，固件里两份 Bank 都应等于它）: ${mod:0:16}…"
