"""The text of the Settings > EMAIL verification PIN (email_connect.py) in every client language: one table, MESSAGES
(message id -> BCP 47 tag -> text), every id in every language with the same placeholders. `problems()` checks it; it
is a startup content check (startup.content_checks) and a test.

- "subject", "body": the email (plain text) sent by SMTP.
- "inbox": the in-game inbox message that carries the PIN where no email can be sent (ARCANE_EMAIL_DELIVERY=inbox, the
  offline build). The client shows it through a key whose text is just "{0}" (email_connect.TEXT_KEY), with "<br>"
  line breaks as its own mail texts use.

Placeholders: {pin}, {minutes} (until the PIN expires), and the game's own labels on the way to the PIN field, taken
from the player's localization so they read as on the screen: {settings} (SETTINGS_HEADER), {email_button}
(EMAIL_CONNECT_NOT_FINISHED), {have_pin} (EMAIL_CONNECT_ALREADY_HAVE_PIN).
"""

from __future__ import annotations

from arcane_server.news_i18n import LANGUAGES, placeholders

M = dict[str, str]

# the game's labels each text names (placeholder -> localization key)
LABELS: dict[str, str] = {"settings": "SETTINGS_HEADER", "email_button": "EMAIL_CONNECT_NOT_FINISHED",
                          "have_pin": "EMAIL_CONNECT_ALREADY_HAVE_PIN"}

MESSAGES: dict[str, M] = {
    "subject": {
        "en": "Your email verification PIN: {pin}",
        "fr": "Ton code PIN de vérification d'e-mail : {pin}",
        "de": "Deine PIN zur Bestätigung der E-Mail: {pin}",
        "it": "Il tuo PIN di verifica email: {pin}",
        "ja": "メール認証用のPIN：{pin}",
        "ko": "이메일 인증 PIN: {pin}",
        "ru": "PIN-код для подтверждения эл. почты: {pin}",
        "es": "Tu PIN de verificación de correo: {pin}",
        "zh-Hans": "电子邮件验证 PIN 码：{pin}",
        "zh-Hant": "電子郵件驗證 PIN 碼：{pin}",
        "pt-BR": "Seu PIN de verificação de e-mail: {pin}",
    },
    "body": {
        "en": "Your PIN is {pin}.\n\nEnter it in the game's PIN window, or later under {settings} > {email_button} > "
              "{have_pin}\nThe PIN expires in {minutes} minutes.\n\nIf you did not ask for this PIN, ignore this email.",
        "fr": "Ton code PIN est {pin}.\n\nSaisis-le dans la fenêtre du code PIN du jeu, ou plus tard dans {settings} > "
              "{email_button} > {have_pin}\nLe code PIN expire dans {minutes} minutes.\n\nSi tu n'as pas demandé ce "
              "code PIN, ignore cet e-mail.",
        "de": "Deine PIN lautet {pin}.\n\nGib sie im PIN-Fenster des Spiels ein oder später unter {settings} > "
              "{email_button} > {have_pin}\nDie PIN läuft in {minutes} Minuten ab.\n\nWenn du diese PIN nicht "
              "angefordert hast, ignoriere diese E-Mail.",
        "it": "Il tuo PIN è {pin}.\n\nInseriscilo nella finestra del PIN del gioco, oppure più tardi in {settings} > "
              "{email_button} > {have_pin}\nIl PIN scade tra {minutes} minuti.\n\nSe non hai richiesto questo PIN, "
              "ignora questa email.",
        "ja": "PINは {pin} です。\n\nゲームのPIN入力画面で入力するか、あとで {settings} > {email_button} > {have_pin} "
              "から入力してください。PINの有効期限は{minutes}分です。\n\nこのPINに心当たりがない場合は、このメールを無視してください。",
        "ko": "PIN은 {pin}입니다.\n\n게임의 PIN 입력 창에 입력하거나, 나중에 {settings} > {email_button} > {have_pin}에서 "
              "입력하세요. PIN은 {minutes}분 후에 만료됩니다.\n\nPIN을 요청하지 않았다면 이 이메일을 무시하세요.",
        "ru": "Ваш PIN-код: {pin}.\n\nВведите его в окне PIN-кода в игре или позже в разделе {settings} > "
              "{email_button} > {have_pin}\nPIN-код действует {minutes} мин.\n\nЕсли вы не запрашивали этот PIN-код, "
              "просто проигнорируйте это письмо.",
        "es": "Tu PIN es {pin}.\n\nIntrodúcelo en la ventana del PIN del juego, o más tarde en {settings} > "
              "{email_button} > {have_pin}\nEl PIN caduca en {minutes} minutos.\n\nSi no has pedido este PIN, ignora "
              "este correo.",
        "zh-Hans": "你的 PIN 码是 {pin}。\n\n请在游戏的 PIN 码输入窗口输入，或稍后到「{settings} > {email_button} > "
                   "{have_pin}」输入。PIN 码将在 {minutes} 分钟后失效。\n\n如果你没有申请这个 PIN 码，请忽略这封邮件。",
        "zh-Hant": "你的 PIN 碼是 {pin}。\n\n請在遊戲的 PIN 碼輸入視窗輸入，或稍後到「{settings} > {email_button} > "
                   "{have_pin}」輸入。PIN 碼將在 {minutes} 分鐘後失效。\n\n如果你沒有申請這個 PIN 碼，請忽略這封郵件。",
        "pt-BR": "Seu PIN é {pin}.\n\nDigite-o na janela do PIN do jogo, ou mais tarde em {settings} > {email_button} > "
                 "{have_pin}\nO PIN expira em {minutes} minutos.\n\nSe você não pediu este PIN, ignore este e-mail.",
    },
    "inbox": {
        "en": "Your email verification PIN is <b>{pin}</b>.<br><br>Enter it in the PIN window, or later under "
              "{settings} > {email_button} > {have_pin}<br>It expires in {minutes} minutes.",
        "fr": "Ton code PIN de vérification d'e-mail est <b>{pin}</b>.<br><br>Saisis-le dans la fenêtre du code PIN, "
              "ou plus tard dans {settings} > {email_button} > {have_pin}<br>Il expire dans {minutes} minutes.",
        "de": "Deine PIN zur Bestätigung der E-Mail lautet <b>{pin}</b>.<br><br>Gib sie im PIN-Fenster ein oder "
              "später unter {settings} > {email_button} > {have_pin}<br>Sie läuft in {minutes} Minuten ab.",
        "it": "Il tuo PIN di verifica email è <b>{pin}</b>.<br><br>Inseriscilo nella finestra del PIN, oppure più "
              "tardi in {settings} > {email_button} > {have_pin}<br>Scade tra {minutes} minuti.",
        "ja": "メール認証用のPINは <b>{pin}</b> です。<br><br>PIN入力画面で入力するか、あとで {settings} > "
              "{email_button} > {have_pin} から入力してください。有効期限は{minutes}分です。",
        "ko": "이메일 인증 PIN은 <b>{pin}</b>입니다.<br><br>PIN 입력 창에 입력하거나, 나중에 {settings} > "
              "{email_button} > {have_pin}에서 입력하세요. {minutes}분 후에 만료됩니다.",
        "ru": "Ваш PIN-код для подтверждения эл. почты: <b>{pin}</b>.<br><br>Введите его в окне PIN-кода или позже в "
              "разделе {settings} > {email_button} > {have_pin}<br>Он действует {minutes} мин.",
        "es": "Tu PIN de verificación de correo es <b>{pin}</b>.<br><br>Introdúcelo en la ventana del PIN, o más "
              "tarde en {settings} > {email_button} > {have_pin}<br>Caduca en {minutes} minutos.",
        "zh-Hans": "你的电子邮件验证 PIN 码是 <b>{pin}</b>。<br><br>请在 PIN 码输入窗口输入，或稍后到「{settings} > "
                   "{email_button} > {have_pin}」输入。PIN 码将在 {minutes} 分钟后失效。",
        "zh-Hant": "你的電子郵件驗證 PIN 碼是 <b>{pin}</b>。<br><br>請在 PIN 碼輸入視窗輸入，或稍後到「{settings} > "
                   "{email_button} > {have_pin}」輸入。PIN 碼將在 {minutes} 分鐘後失效。",
        "pt-BR": "Seu PIN de verificação de e-mail é <b>{pin}</b>.<br><br>Digite-o na janela do PIN, ou mais tarde em "
                 "{settings} > {email_button} > {have_pin}<br>Ele expira em {minutes} minutos.",
    },
}

# every id and the placeholders it must use (the code fills exactly these)
PLACEHOLDERS: dict[str, frozenset[str]] = {
    "subject": frozenset({"pin"}),
    "body": frozenset({"pin", "minutes", *LABELS}),
    "inbox": frozenset({"pin", "minutes", *LABELS}),
}


def tag(language: str | None) -> str:
    """The BCP 47 tag of a client language (GameLanguage name); English for an unknown one."""
    return LANGUAGES.get(language or "", "en")


def text(mid: str, language: str | None, **values: str) -> str:
    return MESSAGES[mid][tag(language)].format(**values)


def problems() -> list[str]:
    """Everything wrong with the table: an id missing or unknown, a language missing or empty, placeholders other
    than the id's (PLACEHOLDERS)."""
    out = []
    tags = set(LANGUAGES.values())
    if set(MESSAGES) != set(PLACEHOLDERS):
        out.append(f"MESSAGES ids {sorted(MESSAGES)} != {sorted(PLACEHOLDERS)}")
    for mid, texts in MESSAGES.items():
        if set(texts) != tags:
            out.append(f"{mid}: missing {sorted(tags - set(texts))}, unknown {sorted(set(texts) - tags)}")
        for t, s in texts.items():
            if not s.strip():
                out.append(f"{mid} [{t}]: empty")
                continue
            try:
                got = placeholders(s)
            except ValueError as e:
                out.append(f"{mid} [{t}]: {e}")
                continue
            if got != PLACEHOLDERS.get(mid, got):
                out.append(f"{mid} [{t}]: placeholders {sorted(got)} != {sorted(PLACEHOLDERS[mid])}")
    return out
