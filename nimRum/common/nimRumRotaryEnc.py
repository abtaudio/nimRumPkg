# Copyright (C) 2021-2027 AbtAudio AB
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# As a special exception, you may link this program with the nimRumLib
# shared libraries (libNimRumTx_ct.so, libNimRumRx_ct.so) provided by
# AbtAudio AB without those libraries being subject to the GPL-3.0.

"""
This code comes from:
https://github.com/nstansby/rpi-rotary-encoder-python

It has been sligthly massaged, but no big differences

So all cred, but no complaints, goes to nstansby (Neal Stansby)
"""

# Class to monitor a rotary encoder and update a value. You can either read the value
# when you need it, by calling getValue(), or you can configure a callback which will
# be called whenever the value changes.


try:
    import RPi.GPIO as GPIO
except (ImportError, RuntimeError):
    # Not a Pi, or the package is absent. RPi.GPIO raises RuntimeError, not
    # ImportError, when it is installed on a board that is not a Raspberry Pi. The
    # class below degrades to rotaryEncAvailable = False; see the NameError in its
    # own handler.
    pass

class nimRumRotaryEnc:

    def __init__(self, leftPin=17, rightPin=27, callback=None):
        self.leftPin = leftPin
        self.rightPin = rightPin
        self.value = 0
        self.state = '00'
        self.direction = None
        self.callback = callback

        self.rotaryEncAvailable = False
        try:
            GPIO.setmode(GPIO.BCM)
            GPIO.setup(self.leftPin, GPIO.IN) #, pull_up_down=GPIO.PUD_DOWN)
            GPIO.setup(self.rightPin, GPIO.IN) #, pull_up_down=GPIO.PUD_DOWN)
            GPIO.add_event_detect(self.leftPin, GPIO.BOTH, callback=self.transitionOccurred)
            GPIO.add_event_detect(self.rightPin, GPIO.BOTH, callback=self.transitionOccurred)
            self.rotaryEncAvailable = True
        # NameError is the load-bearing one: when the import above failed, GPIO is
        # undefined and the first reference here raises it. The rest are what the
        # GPIO calls themselves raise on a board that has them but cannot claim
        # the pins. Exception-based rather than bare so Ctrl-C is not swallowed.
        except (NameError, RuntimeError, ValueError, AttributeError):
            print("nimRumRotaryEnc NOT enabled, reading " + __file__ + " migth help")

    def transitionOccurred(self, channel):
        p1 = GPIO.input(self.leftPin)
        p2 = GPIO.input(self.rightPin)
        newState = "{}{}".format(p1, p2)

        if self.state == "00": # Resting position
            if newState == "01": # Turned right 1
                self.direction = "R"
            elif newState == "10": # Turned left 1
                self.direction = "L"

        elif self.state == "01": # R1 or L3 position
            if newState == "11": # Turned right 1
                self.direction = "R"
            elif newState == "00": # Turned left 1
                if self.direction == "L":
                    self.value = self.value - 1
                    if self.callback is not None:
                        self.callback(self.value, self.direction)

        elif self.state == "10": # R3 or L1
            if newState == "11": # Turned left 1
                self.direction = "L"
            elif newState == "00": # Turned right 1
                if self.direction == "R":
                    self.value = self.value + 1
                    if self.callback is not None:
                        self.callback(self.value, self.direction)

        else: # self.state == "11"
            if newState == "01": # Turned left 1
                self.direction = "L"
            elif newState == "10": # Turned right 1
                self.direction = "R"
            elif newState == "00":
                # Skipped an intermediate 01 or 10 state, but if we know direction
                # then a turn is complete
                if self.direction == "L":
                    self.value = self.value - 1
                    if self.callback is not None:
                        self.callback(self.value, self.direction)
                elif self.direction == "R":
                    self.value = self.value + 1
                    if self.callback is not None:
                        self.callback(self.value, self.direction)

        self.state = newState

    def getValue(self):
        return self.value



def cb(val, dir):
   print(val, dir)

if __name__ == "__main__":

   d = nimRumRotaryEnc(callback=cb)

   while 1:
      pass

