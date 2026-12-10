"""Interface strings in the twenty languages of the Maze website.

English and Turkish live here; the other languages are JSON files in
./locales/<code>.json, loaded on first use. `t()` falls back to English and
then to the key itself, so a missing translation shows an untranslated label
rather than an empty widget — the tests check that every table has the same
keys and placeholders, which is what actually keeps them in step.
"""

import json
import os
from pathlib import Path

# (code, native name, English name, script group) in website order.
LANGUAGES: tuple[tuple[str, str, str, str], ...] = (
    ("en", "English", "English", "Latin"),
    ("tr", "Türkçe", "Turkish", "Latin"),
    ("az", "Azərbaycanca", "Azerbaijani", "Latin"),
    ("de", "Deutsch", "German", "Latin"),
    ("es", "Español", "Spanish", "Latin"),
    ("fr", "Français", "French", "Latin"),
    ("it", "Italiano", "Italian", "Latin"),
    ("pt_BR", "Português (Brasil)", "Portuguese (Brazil)", "Latin"),
    ("nl", "Nederlands", "Dutch", "Latin"),
    ("pl", "Polski", "Polish", "Latin"),
    ("id", "Bahasa Indonesia", "Indonesian", "Latin"),
    ("vi", "Tiếng Việt", "Vietnamese", "Latin"),
    ("ru", "Русский", "Russian", "Cyrillic"),
    ("uk", "Українська", "Ukrainian", "Cyrillic"),
    ("ar", "العربية", "Arabic", "Arabic"),
    ("fa", "فارسی", "Persian", "Arabic"),
    ("hi", "हिन्दी", "Hindi", "Devanagari"),
    ("zh_CN", "简体中文", "Chinese (Simplified)", "Chinese, Japanese, Korean"),
    ("zh_TW", "繁體中文", "Chinese (Traditional)", "Chinese, Japanese, Korean"),
    ("ja", "日本語", "Japanese", "Chinese, Japanese, Korean"),
    ("ko", "한국어", "Korean", "Chinese, Japanese, Korean"),
)
SUPPORTED: frozenset[str] = frozenset(c for c, *_ in LANGUAGES)
RTL: frozenset[str] = frozenset({"ar", "fa"})
_LOCALES = Path(__file__).resolve().parent / "locales"
_loaded: dict[str, dict[str, str]] = {}


def normalize(code: object) -> str | None:
    """'pt_BR.UTF-8', 'zh-hk', 'de_AT' → a supported code, or None."""
    if not isinstance(code, str) or not code.strip():
        return None
    c = code.strip().split(".")[0].split("@")[0].replace("-", "_")
    lang, _, region = c.partition("_")
    lang, region = lang.lower(), region.upper()
    if lang == "zh":
        return "zh_TW" if region in ("TW", "HK", "MO") else "zh_CN"
    if lang == "pt":
        return "pt_BR"
    return lang if lang in SUPPORTED else None


SYSTEM = "system"


def system_language() -> str:
    """The language the system was installed in (LC_ALL, LC_MESSAGES, LANG,
    then LANGUAGE); English when Maze does not ship it."""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        c = normalize(os.environ.get(var))
        if c:
            return c
    for part in (os.environ.get("LANGUAGE") or "").split(":"):
        c = normalize(part)
        if c:
            return c
    return "en"


def resolve(setting: str | None) -> str:
    """The language to show for a setting: "system" (or anything unknown)
    follows the system, a supported code is used as is."""
    if setting == SYSTEM:
        return system_language()
    return normalize(setting) or system_language()


def is_rtl(lang: str) -> bool:
    return lang in RTL

STRINGS: dict[str, dict[str, str]] = {
    "en": {
        # ── shell ──────────────────────────────────────────────────────────
        "app_name": "MAZE CLOAK",
        "tab_overview": "Overview",
        "tab_interfaces": "Interfaces",
        "tab_schedule": "Schedule",
        "tab_settings": "Settings",
        "tip_minimize": "Minimize",
        "tip_maximize": "Maximize / Restore",
        "tip_close": "Minimize to tray",

        # ── overview ───────────────────────────────────────────────────────
        "state_on": "Cloaked",
        "state_off": "Not cloaked",
        "state_paused_vpn": "Paused — VPN active",
        "state_no_schedule": "Cloaked — manual rotation only",
        "state_daemon_off": "Daemon not running",
        "state_stale": "Daemon stopped unexpectedly",
        "btn_enable": "ENABLE CLOAK",
        "btn_disable": "DISABLE CLOAK",
        "btn_rotate_now": "Rotate now",

        "hero_showing": "SHOWING ON THE NETWORK",
        "hero_appears_as": "appears as",
        "hero_no_vendor": "no vendor behind it",
        "hero_hardware": "hardware",
        "hero_exposed": "this is your permanent address",
        "sec_cloaked_interfaces": "CLOAKED INTERFACES",
        "sec_identity": "NETWORK IDENTITY",
        "id_layer_hostname": "Hostname hidden",
        "id_layer_dhcp": "DHCP IDs follow the MAC",
        "id_layer_ipv6": "Private IPv6",
        "id_layer_discovery": "Local discovery off",
        "id_none_applied": "Only the MAC is hidden — the identity layers are not applied.",
        "id_no_leaks": "No other identity leaks found. Changes apply from the next "
                       "connection.",
        "id_find_hidden": "\u201c{name}\u201d is saved as a hidden network: its name is "
                          "broadcast in every scan, wherever you are. Unless the "
                          "access point really hides its name, untick \u201cHidden "
                          "network\u201d in its settings.",
        "id_find_hostname": "\u201c{name}\u201d is set to send your hostname over DHCP, "
                            "which overrides Maze Cloak for that network.",
        "id_find_eui64": "\u201c{name}\u201d builds its IPv6 address from the MAC "
                         "(EUI-64). Set IPv6 address generation to \u201cDefault\u201d.",
        "id_find_ipv6": "\u201c{name}\u201d turns IPv6 privacy addresses off for that "
                        "network.",
        "id_find_avahi": "Avahi is running and announces this computer's name on the "
                         "local network. Stop it with: sudo systemctl disable --now "
                         "avahi-daemon",

        "card_rotation": "Rotation",
        "card_identity": "Identity",
        "card_integration": "Maze integration",

        "lbl_next": "Next",
        "lbl_last": "Last",
        "lbl_count": "Rotations",
        "lbl_strategy": "Strategy",
        "lbl_interval": "Every",
        "lbl_interfaces": "Interfaces",
        "lbl_never": "never",
        "lbl_due": "due now",
        "lbl_unknown": "unknown",
        "lbl_none": "none",

        "nm_active": "Reported to Maze tools",
        "nm_inactive": "Not reported",
        "nm_elsewhere": "Enabled by another tool",
        "nm_hint": "Maze Control Center reads this to show your MAC randomisation status.",

        "daemon_running": "Running",
        "daemon_stopped": "Stopped",
        "daemon_missing": "Not installed",
        "btn_daemon_start": "Start daemon",
        "btn_daemon_stop": "Stop daemon",

        # ── interfaces ─────────────────────────────────────────────────────
        "col_interface": "INTERFACE",
        "col_current": "CURRENT MAC",
        "col_hardware": "HARDWARE MAC",
        "col_vendor": "VENDOR",
        "col_type": "TYPE",
        "col_state": "STATE",
        "col_cloak": "CLOAK",
        "type_wireless": "Wi-Fi",
        "type_wired": "Ethernet",
        "state_up": "up",
        "state_down": "down",
        "iface_hint": "Untick an interface to leave its address alone. "
                      "With nothing ticked, every physical interface is rotated.",
        "iface_empty": "No physical network interfaces found.",
        "btn_rotate_iface": "Rotate",
        "btn_restore_iface": "Restore",

        # ── schedule ───────────────────────────────────────────────────────
        "sched_group": "ROTATION",
        "sched_enable": "Rotate the address on a timer",
        "sched_interval": "Rotation interval:",
        "sched_minutes": "minutes",
        "sched_on_start": "Rotate immediately when the cloak is enabled",
        "sched_on_start_hint": "Also for interfaces that are already randomised. "
                              "An interface on its hardware address is always "
                              "rotated at start, whatever this says.",
        "sched_pause_vpn": "Pause timed rotation while a VPN tunnel is up",
        "sched_pause_vpn_hint": "Changing the address bounces the link the tunnel "
                               "runs over, which drops the VPN for a few seconds. "
                               "Only the timer pauses: an interface still on its "
                               "hardware address is rotated at start anyway, and "
                               "\u201cRotate now\u201d always works.",
        "sched_restore": "Restore the hardware address when the cloak is turned off",

        "strategy_group": "ADDRESS STYLE",
        "strategy_full_random": "Fully random",
        "strategy_full_random_desc": "Every byte random. Maximum unlinkability, but "
                                     "stands out on a network of recognisable vendors.",
        "strategy_keep_vendor": "Keep my vendor prefix",
        "strategy_keep_vendor_desc": "Keeps the first three bytes of the hardware "
                                     "address, randomises the rest. Blends in; leaks "
                                     "your adapter's make.",
        "strategy_random_vendor": "Random vendor prefix",
        "strategy_random_vendor_desc": "Borrows the shape of a common consumer OUI. "
                                       "Blends in without revealing your hardware.",

        # ── settings ───────────────────────────────────────────────────────
        "set_nm_group": "NETWORKMANAGER",
        "set_nm_enable": "Let NetworkManager randomise as well",
        "set_nm_scan": "Randomise the address used while scanning for networks",
        "set_nm_scan_hint": "Applies before you connect to anything — this is the "
                           "address every access point in range sees.",
        "set_nm_cloned": "Address once connected:",
        "cloned_random": "New address every connection",
        "cloned_per_boot": "Per network, new after reboot",
        "cloned_stable": "Stable per network",
        "cloned_stable_hint": "\u201cNew after reboot\u201d keeps captive portals "
                             "working for the session and is a new device the next day. "
                             "\u201cStable\u201d keeps them and MAC-based Wi-Fi "
                             "allowlists working for good, but every visit to the same "
                             "network can be linked.",

        "set_id_group": "NETWORK IDENTITY",
        "set_id_hostname": "Don't send the hostname to DHCP servers",
        "set_id_hostname_hint": "Otherwise every network you join learns this "
                                "computer's name — whatever the MAC says.",
        "set_id_dhcp": "Tie DHCP client IDs to the randomised MAC",
        "set_id_dhcp_hint": "NetworkManager's IPv6 default is one permanent ID derived "
                            "from /etc/machine-id, sent to every network.",
        "set_id_ipv6": "Use private IPv6 addresses",
        "set_id_ipv6_hint": "Temporary addresses for outgoing traffic, never one built "
                            "from the MAC.",
        "set_id_discovery": "Don't announce this computer on the local network",
        "set_id_discovery_hint": "Turns off LLMNR and mDNS in systemd-resolved. "
                                 "\u201cname.local\u201d lookups stop working.",
        "set_id_hint": "Written into the same NetworkManager file as the MAC settings, "
                       "so they need the option above. Profiles with their own value for "
                       "a setting keep it; the Overview tab lists them.",

        "set_daemon_group": "DAEMON",
        "set_daemon_hint": "The daemon performs the rotation. It runs as root under "
                          "systemd; this window only writes settings.",
        "set_autostart": "Start Maze Cloak on login",
        "set_autostart_hint": "On by default. Rotation itself is the daemon's job and "
                             "continues whether or not this window is open.",

        "set_ui_group": "INTERFACE",
        "set_theme": "Theme:",
        "set_language": "Language:",
        "lang_system": "System default",
        "translation_report_hint": "Spotted a wrong or awkward translation? Please let us know — every report helps.",
        "translation_report_link": "Report a translation issue",
        "set_start_hidden": "Start hidden in the system tray",
        "set_notify": "Notify when the address changes",

        "theme_dark": "Dark",
        "theme_light": "Light",

        # ── banners & messages ─────────────────────────────────────────────
        "warn_readonly": "Settings are read-only: this account cannot write "
                        "{path}. Add yourself to the '{group}' group and log back in.",
        "warn_no_daemon": "The Maze Cloak daemon is not installed. "
                         "Run scripts/setup-daemon.sh to install it.",
        "warn_daemon_stopped": "The daemon is installed but not running — nothing "
                              "is rotating.",
        "warn_no_hw_addr": "The hardware address of {iface} could not be read, so it "
                          "cannot be restored later.",
        "err_save": "Could not save settings: {err}",
        "err_service": "Could not control the daemon: {err}",
        "msg_cancelled": "Cancelled.",
        "msg_rotated": "{count} interface(s) rotated.",
        "msg_rotate_failed": "Rotation failed: {err}",

        # ── tray ───────────────────────────────────────────────────────────
        "tray_show": "Show",
        "tray_enable": "Enable cloak",
        "tray_disable": "Disable cloak",
        "tray_rotate": "Rotate now",
        "tray_quit": "Quit",
        "notify_title": "Maze Cloak",
        "notify_rotated": "New address on {iface}: {mac}",
        "notify_enabled": "Cloak enabled — your MAC address is now randomised.",
        "notify_disabled": "Cloak disabled — hardware address restored.",
    },

    "tr": {
        # ── shell ──────────────────────────────────────────────────────────
        "app_name": "MAZE CLOAK",
        "tab_overview": "Genel Bakış",
        "tab_interfaces": "Arayüzler",
        "tab_schedule": "Zamanlama",
        "tab_settings": "Ayarlar",
        "tip_minimize": "Küçült",
        "tip_maximize": "Büyüt / Geri al",
        "tip_close": "Sistem tepsisine indir",

        # ── overview ───────────────────────────────────────────────────────
        "state_on": "Gizlenmiş",
        "state_off": "Gizlenmemiş",
        "state_paused_vpn": "Duraklatıldı — VPN etkin",
        "state_no_schedule": "Gizlenmiş — yalnızca elle değiştirme",
        "state_daemon_off": "Servis çalışmıyor",
        "state_stale": "Servis beklenmedik şekilde durdu",
        "btn_enable": "GİZLEMEYİ AÇ",
        "btn_disable": "GİZLEMEYİ KAPAT",
        "btn_rotate_now": "Şimdi değiştir",

        "hero_showing": "AĞA GÖSTERİLEN ADRES",
        "hero_appears_as": "şöyle görünüyor:",
        "hero_no_vendor": "arkasında üretici yok",
        "hero_hardware": "donanım",
        "hero_exposed": "bu sizin kalıcı adresiniz",
        "sec_cloaked_interfaces": "GİZLENEN ARAYÜZLER",
        "sec_identity": "AĞ KİMLİĞİ",
        "id_layer_hostname": "Bilgisayar adı gizli",
        "id_layer_dhcp": "DHCP kimlikleri MAC'i izliyor",
        "id_layer_ipv6": "Gizli IPv6",
        "id_layer_discovery": "Yerel keşif kapalı",
        "id_none_applied": "Yalnızca MAC gizleniyor — kimlik katmanları uygulanmıyor.",
        "id_no_leaks": "Başka bir kimlik sızıntısı bulunamadı. Değişiklikler bir "
                       "sonraki bağlantıdan itibaren geçerli olur.",
        "id_find_hidden": "\u201c{name}\u201d gizli ağ olarak kayıtlı: adı nerede "
                          "olursanız olun her taramada yayınlanır. Erişim noktası adını "
                          "gerçekten gizlemiyorsa ağ ayarlarında \u201cGizli ağ\u201d "
                          "seçeneğini kaldırın.",
        "id_find_hostname": "\u201c{name}\u201d bilgisayar adınızı DHCP ile gönderecek "
                            "şekilde ayarlı; bu, o ağ için Maze Cloak'u geçersiz kılar.",
        "id_find_eui64": "\u201c{name}\u201d IPv6 adresini MAC'ten türetiyor (EUI-64). "
                         "IPv6 adres üretimini \u201cVarsayılan\u201d yapın.",
        "id_find_ipv6": "\u201c{name}\u201d o ağ için IPv6 gizlilik adreslerini "
                        "kapatıyor.",
        "id_find_avahi": "Avahi çalışıyor ve bu bilgisayarın adını yerel ağa duyuruyor. "
                         "Durdurmak için: sudo systemctl disable --now avahi-daemon",

        "card_rotation": "Değişim",
        "card_identity": "Kimlik",
        "card_integration": "Maze entegrasyonu",

        "lbl_next": "Sonraki",
        "lbl_last": "Son",
        "lbl_count": "Değişim sayısı",
        "lbl_strategy": "Yöntem",
        "lbl_interval": "Sıklık",
        "lbl_interfaces": "Arayüzler",
        "lbl_never": "hiç",
        "lbl_due": "şimdi",
        "lbl_unknown": "bilinmiyor",
        "lbl_none": "yok",

        "nm_active": "Maze araçlarına bildiriliyor",
        "nm_inactive": "Bildirilmiyor",
        "nm_elsewhere": "Başka bir araç tarafından açılmış",
        "nm_hint": "Maze Control Center, MAC randomizasyon durumunuzu buradan okur.",

        "daemon_running": "Çalışıyor",
        "daemon_stopped": "Durduruldu",
        "daemon_missing": "Kurulu değil",
        "btn_daemon_start": "Servisi başlat",
        "btn_daemon_stop": "Servisi durdur",

        # ── interfaces ─────────────────────────────────────────────────────
        "col_interface": "ARAYÜZ",
        "col_current": "GÜNCEL MAC",
        "col_hardware": "DONANIM MAC",
        "col_vendor": "ÜRETİCİ",
        "col_type": "TÜR",
        "col_state": "DURUM",
        "col_cloak": "GİZLE",
        "type_wireless": "Wi-Fi",
        "type_wired": "Ethernet",
        "state_up": "açık",
        "state_down": "kapalı",
        "iface_hint": "Adresine dokunulmasını istemediğiniz arayüzün işaretini kaldırın. "
                      "Hiçbiri işaretli değilse tüm fiziksel arayüzler değiştirilir.",
        "iface_empty": "Fiziksel ağ arayüzü bulunamadı.",
        "btn_rotate_iface": "Değiştir",
        "btn_restore_iface": "Geri yükle",

        # ── schedule ───────────────────────────────────────────────────────
        "sched_group": "DEĞİŞİM",
        "sched_enable": "Adresi zamanlayıcıyla değiştir",
        "sched_interval": "Değişim aralığı:",
        "sched_minutes": "dakika",
        "sched_on_start": "Gizleme açıldığında hemen değiştir",
        "sched_on_start_hint": "Zaten rastgele adreste olan arayüzler için de. Donanım "
                              "adresinde olan bir arayüz, bu ayar ne olursa olsun "
                              "açılışta her zaman değiştirilir.",
        "sched_pause_vpn": "VPN tüneli açıkken zamanlı değişimi duraklat",
        "sched_pause_vpn_hint": "Adresi değiştirmek tünelin üzerinde çalıştığı bağlantıyı "
                               "sıfırlar ve VPN birkaç saniyeliğine düşer. Yalnızca "
                               "zamanlayıcı durur: hâlâ donanım adresinde olan bir "
                               "arayüz açılışta yine değiştirilir, \u201cŞimdi "
                               "değiştir\u201d her zaman çalışır.",
        "sched_restore": "Gizleme kapatıldığında donanım adresini geri yükle",

        "strategy_group": "ADRES BİÇİMİ",
        "strategy_full_random": "Tamamen rastgele",
        "strategy_full_random_desc": "Her bayt rastgele. En yüksek takip edilemezlik, "
                                     "ama tanıdık üreticilerin olduğu bir ağda göze çarpar.",
        "strategy_keep_vendor": "Üretici önekimi koru",
        "strategy_keep_vendor_desc": "Donanım adresinin ilk üç baytını korur, gerisini "
                                     "rastgeleleştirir. Göze çarpmaz; adaptörünüzün "
                                     "markasını açık eder.",
        "strategy_random_vendor": "Rastgele üretici öneki",
        "strategy_random_vendor_desc": "Yaygın bir tüketici OUI'sinin biçimini ödünç alır. "
                                       "Donanımınızı ele vermeden göze çarpmaz.",

        # ── settings ───────────────────────────────────────────────────────
        "set_nm_group": "NETWORKMANAGER",
        "set_nm_enable": "NetworkManager da rastgeleleştirsin",
        "set_nm_scan": "Ağ taraması sırasında kullanılan adresi rastgeleleştir",
        "set_nm_scan_hint": "Herhangi bir ağa bağlanmadan önce geçerlidir — menzildeki "
                           "her erişim noktasının gördüğü adres budur.",
        "set_nm_cloned": "Bağlandıktan sonraki adres:",
        "cloned_random": "Her bağlantıda yeni adres",
        "cloned_per_boot": "Ağ başına, yeniden başlatınca yeni",
        "cloned_stable": "Ağ başına sabit",
        "cloned_stable_hint": "\u201cYeniden başlatınca yeni\u201d, giriş portallarını "
                             "oturum boyunca çalışır tutar; ertesi gün yeni bir cihaz "
                             "olursunuz. \u201cSabit\u201d, portalları ve MAC tabanlı "
                             "Wi-Fi izin listelerini kalıcı olarak çalışır tutar, ama aynı "
                             "ağa her gelişiniz ilişkilendirilebilir.",

        "set_id_group": "AĞ KİMLİĞİ",
        "set_id_hostname": "Bilgisayar adını DHCP sunucularına gönderme",
        "set_id_hostname_hint": "Aksi halde bağlandığınız her ağ, MAC ne olursa olsun "
                                "bu bilgisayarın adını öğrenir.",
        "set_id_dhcp": "DHCP istemci kimliklerini rastgele MAC'e bağla",
        "set_id_dhcp_hint": "NetworkManager'ın IPv6 varsayılanı, /etc/machine-id'den "
                            "türetilen ve her ağa gönderilen kalıcı tek bir kimliktir.",
        "set_id_ipv6": "Gizli IPv6 adresleri kullan",
        "set_id_ipv6_hint": "Giden trafik için geçici adresler; asla MAC'ten "
                            "türetilmiş bir adres değil.",
        "set_id_discovery": "Bu bilgisayarı yerel ağa duyurma",
        "set_id_discovery_hint": "systemd-resolved'da LLMNR ve mDNS'i kapatır. "
                                 "\u201cad.local\u201d sorguları çalışmaz.",
        "set_id_hint": "MAC ayarlarıyla aynı NetworkManager dosyasına yazılır, bu yüzden "
                       "yukarıdaki seçeneğin açık olması gerekir. Bir ayar için kendi "
                       "değeri olan profiller onu korur; Genel Bakış sekmesi bunları "
                       "listeler.",

        "set_daemon_group": "SERVİS",
        "set_daemon_hint": "Değişimi servis gerçekleştirir. systemd altında root olarak "
                          "çalışır; bu pencere yalnızca ayarları yazar.",
        "set_autostart": "Maze Cloak'u oturum açılışında başlat",
        "set_autostart_hint": "Varsayılan olarak açık. Adres değişimi servisin işidir ve "
                             "bu pencere kapalıyken de sürer.",

        "set_ui_group": "ARAYÜZ",
        "set_theme": "Tema:",
        "set_language": "Dil:",
        "lang_system": "Sistem varsayılanı",
        "translation_report_hint": "Hatalı ya da tuhaf bir çeviri mi gördünüz? Lütfen bize bildirin — her bildirim işe yarar.",
        "translation_report_link": "Çeviri hatası bildir",
        "set_start_hidden": "Sistem tepsisinde gizli başlat",
        "set_notify": "Adres değiştiğinde bildir",

        "theme_dark": "Koyu",
        "theme_light": "Açık",

        # ── banners & messages ─────────────────────────────────────────────
        "warn_readonly": "Ayarlar salt okunur: bu hesap {path} dosyasına yazamıyor. "
                        "Kendinizi '{group}' grubuna ekleyip yeniden oturum açın.",
        "warn_no_daemon": "Maze Cloak servisi kurulu değil. "
                         "Kurmak için scripts/setup-daemon.sh betiğini çalıştırın.",
        "warn_daemon_stopped": "Servis kurulu ama çalışmıyor — hiçbir şey değişmiyor.",
        "warn_no_hw_addr": "{iface} arayüzünün donanım adresi okunamadı, bu yüzden "
                          "sonradan geri yüklenemez.",
        "err_save": "Ayarlar kaydedilemedi: {err}",
        "err_service": "Servis denetlenemedi: {err}",
        "msg_cancelled": "İptal edildi.",
        "msg_rotated": "{count} arayüzün adresi değiştirildi.",
        "msg_rotate_failed": "Değişim başarısız: {err}",

        # ── tray ───────────────────────────────────────────────────────────
        "tray_show": "Göster",
        "tray_enable": "Gizlemeyi aç",
        "tray_disable": "Gizlemeyi kapat",
        "tray_rotate": "Şimdi değiştir",
        "tray_quit": "Çıkış",
        "notify_title": "Maze Cloak",
        "notify_rotated": "{iface} için yeni adres: {mac}",
        "notify_enabled": "Gizleme açık — MAC adresiniz artık rastgele.",
        "notify_disabled": "Gizleme kapalı — donanım adresi geri yüklendi.",
    },
}


def table(lang: str) -> dict[str, str]:
    """The strings for one language; {} for an unknown or unreadable one."""
    if lang in STRINGS:
        return STRINGS[lang]
    if lang not in SUPPORTED:
        return {}
    if lang not in _loaded:
        try:
            d = json.loads((_LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
            _loaded[lang] = {k: v for k, v in d.items()
                             if isinstance(k, str) and isinstance(v, str)} \
                if isinstance(d, dict) else {}
        except (OSError, ValueError):
            _loaded[lang] = {}
    return _loaded[lang]


def t(key: str, lang: str = "en") -> str:
    return table(lang).get(key) or STRINGS["en"].get(key, key)
