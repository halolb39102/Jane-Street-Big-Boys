# SPDX-License-Identifier: Apache-2.0
"""Independent judges for UART, SPI and I2C. See README.md. They share no code with tools/."""
from .i2c import FAST, FAST_PLUS, STANDARD, Eeprom24C02, I2cChecker, I2cController, I2cTiming
from .pads import ChipPads, PinBank
from .recorder import Recorder, SigrokMissing, sigrok
from .spi import SpiController, SpiDevice
from .uart import UartFormat, UartRx, UartTx
from .wires import Bench, Fault, Judge, Wire, judged, now, sleep
