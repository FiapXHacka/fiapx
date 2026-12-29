#!/usr/bin/env python3
"""Generates e2e/fiapx.postman_collection.json (python3 e2e/build_collection.py).

The collection is the E2E suite (Newman, e2e/run.sh) and the demo script (import it in Postman). Edit this file, not
the JSON: the scripts stay readable here and the JSON is always valid.
"""
import json
import pathlib
import re
import uuid

HERE = pathlib.Path(__file__).parent


def lines(text):
    return [line for line in text.strip("\n").split("\n")]


def request(name, method, url, *, body=None, file=None, headers=None, auth=True, pre=None, test=None,
            follow_redirects=True):
    headers = list(headers or [])
    if auth:
        headers.append({"key": "Authorization", "value": "Bearer {{accessToken}}"})
    req = {"method": method, "header": headers, "url": url}
    if body is not None:
        req["header"].append({"key": "Content-Type", "value": "application/json"})
        raw = json.dumps(body, indent=2, ensure_ascii=False)
        # Numeric variables go unquoted: {"sizeBytes": {{sampleSize}}} is a number once Postman replaces it.
        raw = re.sub(r'"(\{\{\w+Size\}\})"', r"\1", raw)
        req["body"] = {"mode": "raw", "raw": raw}
    if file is not None:
        req["body"] = {"mode": "file", "file": {"src": file}}
    events = []
    if pre:
        events.append({"listen": "prerequest", "script": {"type": "text/javascript", "exec": lines(pre)}})
    if test:
        events.append({"listen": "test", "script": {"type": "text/javascript", "exec": lines(test)}})
    item = {"name": name, "event": events, "request": req}
    if not follow_redirects:
        item["protocolProfileBehavior"] = {"followRedirects": False}
    return item


def folder(name, description, items):
    return {"name": name, "description": description, "item": items}


# ------------------------------------------------------------------ shared steps

def register_and_login(prefix):
    return [
        request(
            f"{prefix} | registrar usuário", "POST", "{{baseUrl}}/auth/register", auth=False,
            pre="""
// A new user per scenario: the runs never collide and the Mailpit search finds only this scenario's e-mails.
pm.collectionVariables.set('email', `e2e-${Date.now()}-${Math.floor(Math.random() * 1e6)}@fiapx.local`);
pm.collectionVariables.set('password', 'senha-e2e-123');
""",
            body={"name": "Usuário E2E", "email": "{{email}}", "password": "{{password}}"},
            test="""
pm.test('201 Created', () => pm.response.to.have.status(201));
""",
        ),
        request(
            f"{prefix} | login", "POST", "{{baseUrl}}/auth/login", auth=False,
            body={"email": "{{email}}", "password": "{{password}}"},
            test="""
pm.test('200 OK com token', () => {
    pm.response.to.have.status(200);
    pm.expect(pm.response.json().accessToken).to.be.a('string');
});
pm.collectionVariables.set('accessToken', pm.response.json().accessToken);
""",
        ),
    ]


def create_upload_complete(prefix, file_var, size_var, file_name, *, loop=None):
    """POST /videos → PUT presigned URL → upload-complete. loop: JS run after upload-complete (e.g. setNextRequest)."""
    return [
        request(
            f"{prefix} | criar vídeo", "POST", "{{baseUrl}}/videos",
            body={"fileName": file_name, "contentType": "video/mp4", "sizeBytes": f"{{{{{size_var}}}}}"},
            test="""
pm.test('201 Created com URL de upload', () => {
    pm.response.to.have.status(201);
    pm.expect(pm.response.json().uploadUrl).to.match(/^https?:\\/\\//);
});
pm.collectionVariables.set('videoId', pm.response.json().videoId);
pm.collectionVariables.set('uploadUrl', pm.response.json().uploadUrl);
""",
        ),
        request(
            f"{prefix} | enviar arquivo (PUT na URL pré-assinada)", "PUT", "{{uploadUrl}}", auth=False,
            headers=[{"key": "Content-Type", "value": "video/mp4"}],
            file=f"{{{{{file_var}}}}}",
            test="""
pm.test('200 OK do S3', () => pm.response.to.have.status(200));
""",
        ),
        request(
            f"{prefix} | confirmar upload", "POST", "{{baseUrl}}/videos/{{videoId}}/upload-complete",
            test="""
pm.test('202 Accepted', () => pm.response.to.have.status(202));
pm.test('status UPLOADED', () => pm.expect(pm.response.json().status).to.eql('UPLOADED'));
""" + (loop or ""),
        ),
    ]


def poll(until_js, *, what, max_attempts="{{pollMaxAttempts}}"):
    """Test script that repeats the current request every 2 s until until_js is true (or the attempts run out)."""
    return f"""
const key = 'poll:' + pm.info.requestName;
const attempt = Number(pm.collectionVariables.get(key) || 0) + 1;
const max = Number(pm.variables.replaceIn('{max_attempts}'));
const done = (() => {{ {until_js} }})();
if (done) {{
    pm.collectionVariables.unset(key);
    pm.test('{what}', () => pm.expect(done).to.be.true);
}} else if (attempt >= max) {{
    pm.collectionVariables.unset(key);
    pm.test('{what}', () => pm.expect.fail(`não aconteceu em ${{attempt}} tentativas: ${{pm.response.text().slice(0, 300)}}`));
}} else {{
    pm.collectionVariables.set(key, attempt);
    pm.execution.setNextRequest(pm.info.requestName);
    setTimeout(() => {{}}, 2000);
}}
"""


# ------------------------------------------------------------------ scenarios

happy = folder(
    "1. Fluxo principal",
    "registrar → login → criar vídeo → PUT na URL pré-assinada → upload-complete → polling até COMPLETED → download do zip",
    register_and_login("1")
    + create_upload_complete("1", "sampleFile", "sampleSize", "aula.mp4")
    + [
        request(
            "1 | aguardar COMPLETED", "GET", "{{baseUrl}}/videos/{{videoId}}",
            test=poll(
                "const v = pm.response.json();"
                " if (v.status === 'FAILED' || v.status === 'EXPIRED') { pm.expect.fail(`terminou em ${v.status}: ${v.errorMessage}`); }"
                " return v.status === 'COMPLETED';",
                what="vídeo COMPLETED",
            ) + """
if (pm.response.json().status === 'COMPLETED') {
    pm.test('frames extraídos e link de download', () => {
        pm.expect(pm.response.json().frameCount).to.be.above(0);
        pm.expect(pm.response.json().downloadUrl).to.eql(`/videos/${pm.collectionVariables.get('videoId')}/download`);
    });
}
""",
        ),
        request(
            "1 | listar meus vídeos", "GET", "{{baseUrl}}/videos",
            test="""
pm.test('o vídeo aparece na lista como COMPLETED', () => {
    const item = pm.response.json().items.find(v => v.id === pm.collectionVariables.get('videoId'));
    pm.expect(item, 'vídeo na lista').to.exist;
    pm.expect(item.status).to.eql('COMPLETED');
});
""",
        ),
        request(
            "1 | pedir o download", "GET", "{{baseUrl}}/videos/{{videoId}}/download", follow_redirects=False,
            test="""
pm.test('302 para a URL pré-assinada do zip', () => {
    pm.response.to.have.status(302);
    pm.expect(pm.response.headers.get('Location')).to.match(/^https?:\\/\\//);
});
pm.collectionVariables.set('downloadUrl', pm.response.headers.get('Location'));
""",
        ),
        request(
            "1 | baixar o zip (URL pré-assinada)", "GET", "{{downloadUrl}}", auth=False,
            test="""
// Like a browser: the bearer token stays with the API (S3 refuses a request with two auth mechanisms).
pm.test('200 com um arquivo zip', () => {
    pm.response.to.have.status(200);
    const bytes = pm.response.stream;
    pm.expect(bytes.length).to.be.above(22);
    pm.expect(String.fromCharCode(bytes[0], bytes[1])).to.eql('PK');
});
""",
        ),
    ],
)

invalid = folder(
    "2. Arquivo inválido",
    "um arquivo que não é vídeo → FAILED com INVALID_VIDEO e e-mail de falha no Mailpit",
    register_and_login("2")
    + create_upload_complete("2", "invalidFile", "invalidSize", "nao-e-video.mp4")
    + [
        request(
            "2 | aguardar e-mail de falha (Mailpit)", "GET",
            '{{mailpitUrl}}/api/v1/search?query=to:"{{email}}"', auth=False,
            test=poll("return pm.response.json().messages_count > 0;", what="e-mail de falha entregue"),
        ),
        request(
            "2 | aguardar FAILED", "GET", "{{baseUrl}}/videos/{{videoId}}",
            test=poll(
                "const v = pm.response.json();"
                " if (v.status === 'COMPLETED') { pm.expect.fail('um arquivo inválido foi processado'); }"
                " return v.status === 'FAILED';",
                what="vídeo FAILED",
            ) + """
if (pm.response.json().status === 'FAILED') {
    pm.test('erro INVALID_VIDEO com mensagem', () => {
        pm.expect(pm.response.json().errorCode).to.eql('INVALID_VIDEO');
        pm.expect(pm.response.json().errorMessage).to.be.a('string').and.not.empty;
    });
}
""",
        ),
        request(
            "2 | download recusado", "GET", "{{baseUrl}}/videos/{{videoId}}/download",
            test="""
pm.test('409: o vídeo não está COMPLETED', () => pm.response.to.have.status(409));
""",
        ),
    ],
)

load = folder(
    "3. Carga leve",
    "{{loadVideos}} vídeos enviados em sequência rápida pelo mesmo usuário; todos chegam a COMPLETED (o worker processa em paralelo)",
    register_and_login("3")
    + create_upload_complete(
        "3", "sampleFile", "sampleSize", "carga.mp4",
        loop="""
const sent = Number(pm.collectionVariables.get('loadSent') || 0) + 1;
if (sent < Number(pm.variables.replaceIn('{{loadVideos}}'))) {
    pm.collectionVariables.set('loadSent', sent);
    pm.execution.setNextRequest('3 | criar vídeo');
} else {
    pm.collectionVariables.unset('loadSent');
}
""",
    )
    + [
        request(
            "3 | aguardar todos COMPLETED", "GET", "{{baseUrl}}/videos?status=COMPLETED&pageSize=50",
            test=poll(
                "return pm.response.json().total === Number(pm.variables.replaceIn('{{loadVideos}}'));",
                what="todos os vídeos COMPLETED",
                max_attempts="{{loadPollMaxAttempts}}",
            ),
        ),
        request(
            "3 | nenhum vídeo falhou", "GET", "{{baseUrl}}/videos?status=FAILED",
            test="""
pm.test('nenhum FAILED', () => pm.expect(pm.response.json().total).to.eql(0));
""",
        ),
    ],
)

collection = {
    "info": {
        "_postman_id": str(uuid.UUID("6f1c7a52-3d1e-4c8b-9a57-2f0d9b6e0e31")),
        "name": "FIAP X - E2E",
        "description": (
            "Fluxo completo da plataforma (fiapx#3). Rode com `e2e/run.sh` (Newman) ou importe no Postman para a demo. "
            "As variáveis `sampleFile`/`invalidFile` apontam para `e2e/fixtures` e os tamanhos precisam bater com os "
            "arquivos (o S3 recusa um PUT diferente do declarado)."
        ),
        "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
    },
    "item": [happy, invalid, load],
    "variable": [
        {"key": "baseUrl", "value": "http://localhost:8080"},
        {"key": "mailpitUrl", "value": "http://localhost:8025"},
        {"key": "sampleFile", "value": "fixtures/sample.mp4"},
        {"key": "sampleSize", "value": "14416"},
        {"key": "invalidFile", "value": "fixtures/not-a-video.mp4"},
        {"key": "invalidSize", "value": "20"},
        {"key": "pollMaxAttempts", "value": "60"},
        {"key": "loadVideos", "value": "10"},
        {"key": "loadPollMaxAttempts", "value": "150"},
    ],
}

out = HERE / "fiapx.postman_collection.json"
out.write_text(json.dumps(collection, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {out}")
