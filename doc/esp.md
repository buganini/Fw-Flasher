# Sample
Simple usage
``` json
{
    "description": "[EspTool] ESP32C3 Blink",
    "type": "esp32c3",
    "erase-flash": false,
    "baudrate": 460800,
    "before": "default-reset",
    "after": "hard-reset",
    "no-stub": false,
    "flash-mode": "dio",
    "flash-size": "2MB",
    "flash-freq": "80m",
    "monitor": true,
    "write-flash": [
        ["0x0", "blink/bootloader.bin"],
        ["0x8000", "blink/partition-table.bin"],
        ["0x10000", "blink/blink.bin"]
    ]
}
```

With Secure Boot and Flash Encryption
``` json
{
    "description": "[EspTool] ESP32C3 Blink with flash encryption + secure boot enabled externally",
    "type": "esp32c3",
    "erase-flash": false,
    "baudrate": 460800,
    "before": "default-reset",
    "after": "hard-reset",
    "no-stub": false,
    "flash-mode": "dio",
    "flash-size": "2MB",
    "flash-freq": "80m",
    "write-flash": [
        ["0x0", "blink/bootloader.bin"],
        ["0x8000", "blink/partition-table.bin"],
        ["0x10000", "blink/blink.bin"]
    ],
    "security": {
        "flash_encryption_key": "", // Leave empty to generate a random key
        "flash_encryption_key_block": "BLOCK_KEY0", 
        "flash_encryption_key_purpose": "XTS_AES_128_KEY",
        "secure_boot_overwrite_bootloader": false,
        "secure_boot_digest": "credentials/secure_boot_digest.bin",
        "secure_boot_digest_block": "BLOCK_KEY1",
        "secure_boot_digest_purpose": "SECURE_BOOT_DIGEST0"
    },
    "efuse": [
        ["DIS_DOWNLOAD_ICACHE", "1"],
        ["DIS_DIRECT_BOOT", "1"],
        ["DIS_USB_JTAG", "1"],
        ["DIS_PAD_JTAG", "1"],
        ["SECURE_BOOT_EN", "1"]
    ],
    "write-protect-efuse": ["DIS_ICACHE"]
}
```

# Notice
Secure Boot and Flash Encryption functions are only tested with esp32c3, following
https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/security/flash-encryption.html

# Arguments
* before

esptool's reset before connecting (default `default-reset`)

* after

reset once the whole procedure is done (default `hard-reset`; `no-reset` stays in the bootloader).
When `efuse` or `write-protect-efuse` are given, esptool writes the flash with `no-reset` and
the last espefuse call performs this reset, so the new firmware does not run before its eFuses
are burned.

* monitor

show the serial output next to the log once flashing is done: `true` (115200 baud) or
`{"baudrate": 921600, "eol": "\n"}`. A line typed below it is sent with Enter, ending
in `eol` (default `"\r\n"`). It reads the port used for flashing, with DTR and RTS deasserted so the
chip is not reset, until the next flash, a profile change or the port goes away. Not in batch
flashing, nor on the OLED flasher. With `"after": "no-reset"` the firmware does not start.

* write-flash

`flash` or `encrypted-flash` according to security settings

* security

configure security accordingly

* efuse

extra efuses to burn after programming
* write-protect-efuse

efuses to lock permanently