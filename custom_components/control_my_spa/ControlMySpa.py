import aiohttp
import aiofiles
import time
import asyncio
import logging
import json
import os
from . import command_verify, const
from .test_simulator import SpaTestSimulator, is_test_mode

_LOGGER = logging.getLogger(__name__)


def _parse_float(value):
    """Převod hodnoty z API na float; prázdný řetězec nebo None -> None."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class ControlMySpa:
    # BASE_URL = 'https://production.controlmyspa.net'
    BASE_URL = 'https://iot.controlmyspa.com'

    def __init__(self, email, password):
        self.email = email
        self.password = password
        self.tokenData = None
        self.userInfo = None
        self.currentSpa = None
        self.waitForResult = True
        self.scheduleFilterIntervalEnum = None
        self.spaId = None
        self.session = None
        self._test_simulator = SpaTestSimulator()

    async def init_session(self):
        if self.session is None:
            # 20s total timeout per request keeps a stalled cloud call from
            # blocking the 60s periodic update tick (aiohttp's 5-min default
            # left last_reported frozen long enough to trip the stale alert).
            self.session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=const.COMMAND_READ_TIMEOUT)
            )

    async def close(self):
        if self.session:
            await self.session.close()
            self.session = None

    def getAuthHeaders(self):
        if not self.tokenData:
            # Without this guard the subscript below raises the unhelpful
            # "'NoneType' object is not subscriptable" instead of naming the
            # real problem.
            raise RuntimeError("no access token, login failed")
        return {
            'Authorization': f"Bearer {self.tokenData['access_token']}",
            **self.getCommonHeaders()
        }

    def getCommonHeaders(self):
        return {
            'Accept': '*/*',
            'Accept-Encoding': 'gzip, deflate, br',
            'Accept-Language': 'en-GB,en;q=0.9',
            'User-Agent': 'cms/34 CFNetwork/3826.500.111.2.2 Darwin/24.4.0'
        }

    async def init(self):
        if is_test_mode():
            return self._test_simulator.activate(self)
        await self.init_session()
        return await self.login() and await self.getWhoAmI() 

    def isLoggedIn(self):
        if not self.tokenData:
            return False
        return self.tokenData['timestamp'] + self.tokenData['expires_in'] * 1000 > int(time.time() * 1000)

    async def login(self):
        try:
            headers = {**self.getCommonHeaders(), 'Content-Type': 'application/json'}
            payload = {'email': self.email, 'password': self.password}
            async with self.session.post(f'{self.BASE_URL}/auth/login', json=payload, headers=headers, ssl=const.VERIFY_SSL) as resp:
                if resp.status == 200:
                    res_json = await resp.json()
                    token = res_json.get('data', {}).get('accessToken')
                    if token:
                        self.tokenData = {
                            'access_token': token,
                            'timestamp': int(time.time() * 1000),
                            'expires_in': 3600
                        }
                        return True
                    else:
                        _LOGGER.error(f"Login Error, no login token: {res_json}")
                else:
                    _LOGGER.error(f"Login Error, HTTP status {resp.status}: {await resp.text()}")
        except Exception as e:
            _LOGGER.error(f"Login Error: {e}")
        return False

    async def getWhoAmI(self):
        try:
            headers = self.getAuthHeaders()
            async with self.session.get(f'{self.BASE_URL}/user-management/profile', headers=headers, ssl=const.VERIFY_SSL) as resp:
                if resp.status == 200:
                    res_json = await resp.json()
                    user = res_json.get('data', {}).get('user')
                    if user:
                        self.userInfo = user
                        _LOGGER.info(f"GetWhoAmI User exists: {user}")
                        return user
                    else:
                        _LOGGER.error(f"GetWhoAmI Unknow data: {res_json}")
                else:
                    _LOGGER.error(f"GetWhoAmI Error, HTTP status {resp.status}: {await resp.text()}")
        except Exception as e:
            _LOGGER.error(f"GetWhoAmI Error: {e}")
        return None

    async def getSpaOwner(self):
        try:
            # Test mode - načtení dat ze souboru
            if const.TEST_SPAOWNER:
                test_file_path = os.path.join(os.path.dirname(__file__), 'testData', 'DataSPA.json')
                try:
                    async with aiofiles.open(test_file_path, 'r', encoding='utf-8') as f:
                        data = await f.read()
                        test_data = json.loads(data)
                        _LOGGER.info(f"Loaded test data from {test_file_path}")
                        return test_data.get('data', {}).get('spas', [])
                except FileNotFoundError:
                    _LOGGER.error(f"Test file not found: {test_file_path}")
                    return None
                except json.JSONDecodeError as e:
                    _LOGGER.error(f"Error parsing JSON file: {e}")
                    return None
                except Exception as e:
                    _LOGGER.error(f"Error loading test data: {e}")
                    return None
            
            # Normální režim - načtení dat z API
            if not self.isLoggedIn() and not await self.login():
                _LOGGER.error("getSpaOwner Error: authentication failed")
                return None

            headers = self.getAuthHeaders()
            async with self.session.get(f'{self.BASE_URL}/spas/owned', headers=headers, ssl=const.VERIFY_SSL) as resp:
                if resp.status == 200:
                    res_json = await resp.json()
                    spas = res_json.get('data', {}).get('spas', [])
                    _LOGGER.info("getSpaOwner OK, count=%s", len(spas) if spas is not None else 0)
                    return spas
                else:
                    _LOGGER.error(f"getSpaOwner Error, HTTP status {resp.status}: {await resp.text()}")
        except Exception as e:
            _LOGGER.error(f"getSpaOwner Error: {e}")
        return None

    async def getSpa(self):
        try:
            if is_test_mode():
                return await self._test_simulator.get_spa(self)

            # Normální režim - načtení dat z API
            if not self.isLoggedIn() and not await self.login():
                _LOGGER.error("GetSpa Error: authentication failed")
                return None
            if not self.spaId:
                return None

            headers = self.getAuthHeaders()
            async with self.session.get(f'{self.BASE_URL}/spas/{self.spaId}/dashboard', headers=headers, ssl=const.VERIFY_SSL) as resp:
                if resp.status == 200:
                    res_json = await resp.json()
                    return self.constructCurrentState(res_json.get('data'))
                else:
                    _LOGGER.error(f"GetSpa Error, HTTP status {resp.status}: {await resp.text()}")
        except Exception as e:
            _LOGGER.error(f"GetSpa Error: {e}")
        return None

    def constructCurrentState(self, spaData):
        try:
            # Uložení raw odpovědi dashboardu na disk místo do logu (dočasně vypnuto)
            # debug_path = os.path.join(os.path.dirname(__file__), "last_spa_dashboard.json")
            # try:
            #     with open(debug_path, "w", encoding="utf-8") as f:
            #         json.dump(spaData, f, ensure_ascii=False, indent=2)
            # except (OSError, TypeError) as dump_err:
            #     _LOGGER.warning("Nepodařilo se uložit last_spa_dashboard.json: %s", dump_err)

            desired_temp = _parse_float(spaData.get("desiredTemp"))
            current_temp = _parse_float(spaData.get("currentTemp"))

            result = {
                'desiredTemp': desired_temp,
                'targetDesiredTemp': desired_temp,
                'currentTemp': current_temp,
                'celsius': bool(spaData['isCelsius']),
                'panelLock': spaData['isPanelLocked'],
                'heaterMode': spaData['heaterMode'],
                'components': spaData.get('components', []),
                'runMode': spaData['heaterMode'],
                'tempRange': spaData['tempRange'],
                'setupParams': {
                    'highRangeLow': spaData['rangeLimits']['highRangeLow'],
                    'highRangeHigh': spaData['rangeLimits']['highRangeHigh'],
                    'lowRangeLow': spaData['rangeLimits']['lowRangeLow'],
                    'lowRangeHigh': spaData['rangeLimits']['lowRangeHigh']
                },
                'time': spaData['time'],
                # 'hour': int(spaData['time'].split(':')[0]) if spaData.get('time') else None,
                # 'minute': int(spaData['time'].split(':')[1]) if spaData.get('time') else None,
                # 'timeNotSet': not bool(spaData.get('time')),
                # 'military': spaData['isMilitaryTime'],
                'serialNumber': spaData['serialNumber'],
                'controllerSoftwareVersion': spaData['systemInfo']['controllerSoftwareVersion'],
                'isOnline': bool(spaData.get('isOnline')),
                'currentFaultMessage': spaData.get('currentFaultMessage'),
                'totalAlerts': spaData.get('totalAlerts'),
                'c8zCurrentState': spaData.get('c8zCurrentState'),
            }
            
            # Načtení TZL zones pokud je TZL připojen
            if spaData.get('primaryTZLStatus') == 'TZL_CONNECTED':
                tzl_state = spaData.get('tzlState', {})
                tzl_light_status = tzl_state.get('tzlLightStatus', {})
                tzl_configuration = tzl_state.get('tzlConfiguration', {})
                tzl_color_settings = tzl_state.get('tzlColorSettings', {})
                
                result['tzlZones'] = tzl_light_status.get('tzlZones', [])
                result['tzlZoneFunctions'] = tzl_configuration.get('tzlZoneFunctions', [])
                result['tzlColors'] = tzl_color_settings.get('tzlColors', [])
            else:
                result['tzlZones'] = []
                result['tzlZoneFunctions'] = []
                result['tzlColors'] = []
                
            return result
        except Exception as e:
            _LOGGER.error(f"constructCurrentState Error: {e}")
            return None

    async def _post_command_and_poll(self, endpoint, payload, verify_fn):
        """Jeden POST, poté poll GET dashboardu do potvrzení stavu (issue #56)."""
        if is_test_mode():
            return await self._test_simulator.post_and_refresh(
                self, endpoint, payload, verify_fn
            )
        try:
            if not self.isLoggedIn() and not await self.login():
                _LOGGER.error("Error in %s: authentication failed", endpoint)
                return None

            headers = {**self.getAuthHeaders(), "Content-Type": "application/json"}
            post_timeout = aiohttp.ClientTimeout(total=const.COMMAND_POST_TIMEOUT)
            try:
                async with self.session.post(
                    f"{self.BASE_URL}{endpoint}",
                    json=payload,
                    headers=headers,
                    ssl=const.VERIFY_SSL,
                    timeout=post_timeout,
                ) as resp:
                    if resp.status == 200:
                        _LOGGER.debug("Command %s: HTTP 200", endpoint)
                    else:
                        text_response = await resp.text()
                        if resp.status == 504:
                            _LOGGER.warning(
                                "Command %s: HTTP 504 (gateway timeout); ověřím stav dashboardem. Data: %s",
                                endpoint,
                                payload,
                            )
                        else:
                            _LOGGER.error(
                                "Command %s: HTTP %s: %s Data: %s",
                                endpoint,
                                resp.status,
                                text_response,
                                payload,
                            )
            except asyncio.TimeoutError:
                _LOGGER.warning(
                    "Command %s: POST timeout (~%ss); ověřím stav dashboardem. Data: %s",
                    endpoint,
                    const.COMMAND_POST_TIMEOUT,
                    payload,
                )

            await asyncio.sleep(const.COMMAND_POLL_INITIAL_DELAY)
            deadline = time.monotonic() + const.COMMAND_POLL_MAX
            while time.monotonic() < deadline:
                state = await self.getSpa()
                if state and verify_fn(state, payload):
                    return state
                remaining = deadline - time.monotonic()
                if remaining <= const.COMMAND_POLL_INTERVAL:
                    break
                await asyncio.sleep(const.COMMAND_POLL_INTERVAL)

            _LOGGER.warning(
                "Command %s: stav nepotvrzen do %ss. Data: %s",
                endpoint,
                const.COMMAND_POLL_MAX,
                payload,
            )
        except Exception as e:
            _LOGGER.error("Error in %s: %s", endpoint, e)
        return None

    async def _postAndRefresh(self, endpoint, payload, *, verify_fn=None):
        if verify_fn is None:
            verify_fn = command_verify.for_endpoint(endpoint, payload)
        return await self._post_command_and_poll(endpoint, payload, verify_fn)

    async def setTemp(self, temp):
        return await self._postAndRefresh("/spa-commands/temperature/value", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "value": temp
        })

    async def setTempRange(self, high):
        return await self._postAndRefresh("/spa-commands/temperature/range", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "range": "HIGH" if high else "LOW"
        })

    async def setTime(self, date, time, military_format=True):
        return await self._postAndRefresh("/spa-commands/time", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "date": date,
            "time": time,
            "isMilitaryFormat": military_format
    })

    async def setPanelLock(self, locked):
        return await self._postAndRefresh("/spa-commands/panel/state", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "state": "LOCK_PANEL" if locked else "UNLOCK_PANEL"
        })

    async def setLightState(self, deviceNumber, desiredState):
        return await self.setComponentState(deviceNumber, desiredState, 'light')

    async def setJetState(self, deviceNumber, desiredState, *, allow_low_circulation=False):
        verify_fn = None
        if allow_low_circulation and desiredState == "OFF":
            verify_fn = command_verify.verify_jet_high_speed_off
        return await self.setComponentState(
            deviceNumber, desiredState, 'jet', verify_fn=verify_fn
        )

    async def setBlowerState(self, deviceNumber, desiredState):
        return await self.setComponentState(deviceNumber, desiredState, 'blower')

    async def setMicrosilkState(self, desiredState):
        """Set the state of the spa's MicroSilk component.

        MicroSilk is exposed by the dashboard as a logical component without
        a port/device number, so its command does not include ``deviceNumber``.
        """
        return await self.setComponentState(None, desiredState, 'microsilk')

    async def setComponentState(self, deviceNumber, desiredState, componentType, *, verify_fn=None):
        payload = {
            "state": desiredState,
            "spaId": self.spaId,
            "via": "MOBILE",
            "componentType": componentType
        }
        # Logical components (currently MicroSilk) do not have a port.  Keep
        # the existing payload for port-addressed components unchanged.
        if deviceNumber is not None:
            payload["deviceNumber"] = deviceNumber
        return await self._postAndRefresh(
            "/spa-commands/component-state", payload, verify_fn=verify_fn
        )

    async def setHeaterMode(self, mode):
        return await self._postAndRefresh("/spa-commands/temperature/heater-mode", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "mode": mode
        })

    #time format "14:30", numOfIntervals 2 hours
    async def setFilterCycle(self, deviceNumber, numOfIntervals, time_str):
        return await self._postAndRefresh("/spa-commands/filter-cycles/schedule", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "deviceNumber": deviceNumber,
            "numOfIntervals": numOfIntervals,
            "time": time_str
        })
    
    #only ON/OFF
    async def setFilter2Toggle(self, state):
        return await self._postAndRefresh("/spa-commands/filter-cycles/toggle-filter2-state", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "state": state,
        })
    
    async def setChromazonePower(self, power_state):
        # Zapne/vypne chromazone (ON/OFF)
        return await self._postAndRefresh("/spa-commands/chromozone/power", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "state": power_state,
        })

    async def setChromazoneFunction(self, zone_state, zone):
        # Nastaví funkci zóny (OFF, PARTY, RELAX, WHEEL, NORMAL)
        return await self._postAndRefresh("/spa-commands/chromozone/state", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "state": zone_state,
            "location": int(zone),
            "locationType": "ZONE",
        })
    
    async def setChromazoneColor(self, color_id, zone):
        # Nastaví barvu pro konkrétní zónu
        return await self._postAndRefresh("/spa-commands/chromozone/color", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "color": color_id,
            "location": int(zone),
            "locationType": "ZONE",
        })

    async def setChromazoneBrightness(self, intensity, zone):
        # Nastaví jas pro konkrétní zónu Jas (Stavy 0,1,2 ... 8)
        return await self._postAndRefresh("/spa-commands/chromozone/intensity", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "intensity": intensity,
            "location": int(zone),
            "locationType": "ZONE",
        })

    async def setChromazoneSpeed(self, speed, zone):
        # Nastaví Rychlost prolínání barev (Stavy 0,1,2 ... 5)
        return await self._postAndRefresh("/spa-commands/chromozone/speed", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "speed": speed,
            "location": int(zone),
            "locationType": "ZONE",
        })

    async def setC8zSpeedState(self, speed_state: str):
        """C8Z tepelné čerpadlo — rychlost (např. C8Z_SPEED_SMART)."""
        return await self._postAndRefresh("/spa-commands/c8zone/state", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "speedState": speed_state,
        })

    async def setC8zHeaterState(self, heater_state: str):
        """C8Z — režim ohřevu (např. C8Z_HEATER_AUTO)."""
        return await self._postAndRefresh("/spa-commands/c8zone/state", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "heaterState": heater_state,
        })

    async def setC8zModeState(self, mode_state: str):
        """C8Z — provozní režim (např. C8Z_MODE_HEAT)."""
        return await self._postAndRefresh("/spa-commands/c8zone/state", {
            "spaId": self.spaId,
            "via": "MOBILE",
            "modeState": mode_state,
        })

    def createTimeOptions(self):
        """Vytvoří seznam časových možností po 15 minutách."""
        time_options = []
        for hour in range(24):
            for minute in [0, 15, 30, 45]:
                time_str = f"{hour:02d}:{minute:02d}"
                time_options.append(time_str)
        return time_options

    def createDurationOptions(self):
        """Vytvoří seznam možností délky filtračního cyklu od 15 minut do 12 hodin."""
        duration_options = []
        
        # 15 minut až 1 hodina (po 15 minutách)
        for minutes in range(15, 61, 15):
            if minutes < 60:
                duration_options.append(f"{minutes}m")
            else:
                duration_options.append("1h")
        
        # 1 hodina 15 minut až 12 hodin (po 15 minutách)
        for hours in range(1, 13):
            for minutes in [0, 15, 30, 45]:
                if hours == 1 and minutes == 0:
                    continue  # "1h" už je v seznamu
                if hours == 12 and minutes > 0:
                    continue  # Pouze "12h"
                
                if minutes == 0:
                    duration_options.append(f"{hours}h")
                else:
                    duration_options.append(f"{hours}h {minutes}m")
        
        return duration_options


    



