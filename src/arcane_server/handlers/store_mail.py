"""Store announcement mail: the client's mails about a store sale, an ad chest or a limited-time pack, sent on the
2023-24 dates their sources give (feature_mail.Dated: every year, whole days in Pacific time, gone when the window
ends; none carries anything). Sources: the window each body names ("available from January 10-19", "from December 30 -
January 02"); the Inferno Ad Chest names none: from the Inferno campaign's launch (2023-01-24) for
feature_mail.UNSTATED_DAYS days. Not sent: the 2023-01 weekend gem sales ("every Saturday & Sunday", no month).

Most of what they announce is not in the served store (their contents and prices are not known: the themed ad chests,
the flash sales, the gem sales, the Legendary / outfit bundles on those dates, the Spring Roar and Haunted Talisman
packs): only the mail is sent.
The Gear Tab mail is store_gear's.
"""

from __future__ import annotations

from arcane_server.content_data import client_key
from arcane_server.handlers import feature_mail
from arcane_server.handlers.feature_mail import Dated

AD_CHESTS = (
    Dated("INBOX_EVENT_202301_WINTERADCHEST_NEW", (1, 10), (1, 19)),
    Dated("INBOX_EVENT_202301_INFERNOADCHEST", (1, 24), (1, 24 + feature_mail.UNSTATED_DAYS - 1)),
    Dated("INBOX_EVENT_202302_VALENTINEADCHEST", (2, 9), (2, 18)),
    Dated(client_key("anniversary_ad_chest_mail"), (3, 10), (3, 19)),
    Dated("INBOX_EVENT_202304_SPRING_ADCHEST", (4, 12), (4, 21)),
    Dated("INBOX_EVENT_202305_MOTHERSDAY_ADCHEST", (5, 13), (5, 22)),
    Dated("INBOX_EVENT_202306_FATHERSDAY_ADCHEST", (6, 19), (6, 28)),
    Dated("INBOX_EVENT_202307_FRIENDSHIPDAY_ADCHEST", (7, 25), (7, 31)),
    Dated("INBOX_EVENT_202306_PAWPARTY_ADCHEST", (8, 13), (8, 22)),
    Dated("INBOX_EVENT_202309_PIXARFEST_ADCHEST", (9, 10), (9, 19)),
    Dated("INBOX_EVENT_202311_FRIENDSGIVING_ADCHEST", (11, 22), (11, 28)),
)
FLASH_SALES = (
    Dated("INBOX_EVENT_202301_FLASH", (1, 14), (1, 17)),
    Dated("INBOX_EVENT_202301_T9GEAR_FLASH", (1, 24), (1, 31)),
    Dated(client_key("anniversary_flash_sale_mail"), (3, 8), (3, 11)),
    Dated("INBOX_EVENT_202304_FLASH", (4, 6), (4, 9)),
    Dated("INBOX_EVENT_202207_FIREWORKSFLASH", (7, 3), (7, 9)),
    Dated("INBOX_EVENT_202310_HALLOWEEN_FLASH", (10, 27), (10, 30)),
    Dated("INBOX_EVENT_202311_FRIENDSGIVING_FLASH", (11, 25), (11, 28)),
    Dated("INBOX_EVENT_202312_NEWYEAR_FLASH", (12, 30), (1, 2)),
)
GEM_SALES = (
    Dated("INBOX_EVENT_202310_GEM_SALE_BONUS", (9, 26), (9, 27)),
)
BUNDLE_SALES = (
    Dated("INBOX_EVENT_202305_JASMINE_ANNIVERSARY_OUTFIT_SALE", (3, 15), (3, 21)),
    Dated("INBOX_EVENT_202305_GREYSUIT_MRSINCREDIBLE_SALE", (5, 23), (5, 28)),
    Dated("INBOX_EVENT_202309_EVILQUEEN_SALE", (9, 14), (9, 17)),
    Dated("INBOX_EVENT_202309_EDNAMODE_SALE", (9, 22), (9, 25)),
    Dated("INBOX_EVENT_202309_PLATINUM_MICKEY_SALE", (11, 26), (11, 30)),
)
PACKS = (
    Dated("INBOX_EVENT_202304_SPRINGROARSTART", (4, 11), (4, 18)),
    Dated("INBOX_EVENT_202304_SPRINGROAR_GUMMI", (4, 18), (4, 24)),
    Dated("INBOX_EVENT_202310_HAUNTED_ARENA_TALISMAN", (10, 22), (10, 31)),
)
MAIL = AD_CHESTS + FLASH_SALES + GEM_SALES + BUNDLE_SALES + PACKS

feature_mail.register_dated("store", MAIL, feature="STORE")
