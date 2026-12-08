################################################################################
# Automatically-generated file. Do not edit!
################################################################################

SHELL = cmd.exe

# Each subdirectory must supply rules for building sources it contributes
device/%.obj: ../device/%.asm $(GEN_OPTS) | $(GEN_FILES) $(GEN_MISC_FILES)
	@echo 'C2000 Compiler - building file: "$<"'
	"C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/bin/cl2000" -v28 -ml -mt --cla_support=cla2 --float_support=fpu32 --tmu_support=tmu0 --vcu_support=vcu2 -Ooff --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test" --include_path="C:/ti/C2000Ware_26_01_00_00" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/device" --include_path="C:/ti/C2000Ware_26_01_00_00/driverlib/f2837xd/driverlib/" --include_path="C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/headers/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/common/include" --define=DEBUG --define=CPU1 --define=RAM --diag_suppress=10063 --diag_warning=225 --diag_wrap=off --display_error_number --gen_func_subsections=on --abi=eabi --preproc_with_compile --preproc_dependency="device/$(basename $(<F)).d_raw" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/CPU1_RAM/syscfg" --obj_directory="device" $(GEN_OPTS__FLAG) "$<"
	@echo 'Finished building: "$<"'
	@echo ' '

device/%.obj: ../device/%.c $(GEN_OPTS) | $(GEN_FILES) $(GEN_MISC_FILES)
	@echo 'C2000 Compiler - building file: "$<"'
	"C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/bin/cl2000" -v28 -ml -mt --cla_support=cla2 --float_support=fpu32 --tmu_support=tmu0 --vcu_support=vcu2 -Ooff --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test" --include_path="C:/ti/C2000Ware_26_01_00_00" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/device" --include_path="C:/ti/C2000Ware_26_01_00_00/driverlib/f2837xd/driverlib/" --include_path="C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/headers/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/common/include" --define=DEBUG --define=CPU1 --define=RAM --diag_suppress=10063 --diag_warning=225 --diag_wrap=off --display_error_number --gen_func_subsections=on --abi=eabi --preproc_with_compile --preproc_dependency="device/$(basename $(<F)).d_raw" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/CPU1_RAM/syscfg" --obj_directory="device" $(GEN_OPTS__FLAG) "$<"
	@echo 'Finished building: "$<"'
	@echo ' '


