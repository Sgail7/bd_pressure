# GNU Arm Embedded build. No Keil license required.
PREFIX ?= arm-none-eabi-
CC := $(PREFIX)gcc
OBJCOPY := $(PREFIX)objcopy
SIZE := $(PREFIX)size
BUILD := build-usb
CPU := -mcpu=cortex-m0plus -mthumb
CPPFLAGS := -DUSE_HAL_DRIVER -DSTM32C011xx -ICore/Inc \
 -IDrivers/STM32C0xx_HAL_Driver/Inc -IDrivers/CMSIS/Include \
 -IDrivers/CMSIS/Device/ST/STM32C0xx/Include
CFLAGS := $(CPU) -std=gnu11 -Os -g3 -funsigned-char -ffunction-sections \
 -fdata-sections -fno-common -fstack-usage -Wall -Wextra -MMD -MP
HAL := stm32c0xx_hal stm32c0xx_hal_cortex stm32c0xx_hal_dma \
 stm32c0xx_hal_dma_ex stm32c0xx_hal_exti stm32c0xx_hal_flash \
 stm32c0xx_hal_flash_ex stm32c0xx_hal_gpio stm32c0xx_hal_i2c \
 stm32c0xx_hal_i2c_ex stm32c0xx_hal_pwr stm32c0xx_hal_pwr_ex \
 stm32c0xx_hal_rcc stm32c0xx_hal_rcc_ex stm32c0xx_hal_tim stm32c0xx_hal_tim_ex
SRC := $(wildcard Core/Src/*.c) $(addprefix Drivers/STM32C0xx_HAL_Driver/Src/,$(addsuffix .c,$(HAL)))
ASM := Drivers/CMSIS/Device/ST/STM32C0xx/Source/Templates/gcc/startup_stm32c011xx.s
OBJ := $(addprefix $(BUILD)/,$(SRC:.c=.o)) $(BUILD)/startup.o
LDFLAGS := $(CPU) -Tusb_stm32c011.ld --specs=nano.specs --specs=nosys.specs \
 -Wl,--gc-sections,-Map=$(BUILD)/bdpressure-usb.map -Wl,--print-memory-usage
.PHONY: all clean
all: $(BUILD)/bdpressure-usb.hex $(BUILD)/bdpressure-usb.bin
	$(SIZE) $(BUILD)/bdpressure-usb.elf
$(BUILD)/bdpressure-usb.elf: $(OBJ) usb_stm32c011.ld
	$(CC) $(LDFLAGS) $(OBJ) -o $@
$(BUILD)/%.o: %.c
	@mkdir -p $(dir $@)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
$(BUILD)/startup.o: $(ASM)
	@mkdir -p $(BUILD)
	$(CC) $(CPU) -g3 -c $< -o $@
$(BUILD)/%.hex: $(BUILD)/%.elf
	$(OBJCOPY) -O ihex $< $@
$(BUILD)/%.bin: $(BUILD)/%.elf
	$(OBJCOPY) -O binary $< $@
clean:
	rm -rf $(BUILD)
-include $(OBJ:.o=.d)
