DOMAIN = "control_my_spa"
VERIFY_SSL = True

# Časování příkazů cloud API (POST + poll GET dashboard, issue #56)
COMMAND_POST_TIMEOUT = 5  # sekund — max čekání na dokončení POST
COMMAND_READ_TIMEOUT = 20  # sekund — GET dashboard / session
COMMAND_POLL_INITIAL_DELAY = 1  # sekund — prodleva před prvním GET po POST
COMMAND_POLL_INTERVAL = 3  # sekund — perioda dalších GET při čekání na stav
COMMAND_POLL_MAX = 60  # sekund — max délka poll smyčky od konce POST

TEST_MODE = None
#TEST_MODE = "Data02"
#TEST_MODE = "Data03"
TEST_SPAOWNER = False
