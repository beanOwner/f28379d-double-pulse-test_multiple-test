################################################################################
# Automatically-generated file. Do not edit!
################################################################################

SHELL = cmd.exe

# Each subdirectory must supply rules for building sources it contributes
%.obj: ../%.c $(GEN_OPTS) | $(GEN_FILES) $(GEN_MISC_FILES)
	@echo 'C2000 Compiler - building file: "$<"'
	"C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/bin/cl2000" -v28 -ml -mt --cla_support=cla2 --float_support=fpu32 --tmu_support=tmu0 --vcu_support=vcu2 -Ooff --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test" --include_path="C:/ti/C2000Ware_26_01_00_00" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/device" --include_path="C:/ti/C2000Ware_26_01_00_00/driverlib/f2837xd/driverlib/" --include_path="C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/headers/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/common/include" --define=DEBUG --define=CPU1 --define=RAM --diag_suppress=10063 --diag_warning=225 --diag_wrap=off --display_error_number --gen_func_subsections=on --abi=eabi --preproc_with_compile --preproc_dependency="$(basename $(<F)).d_raw" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/CPU1_RAM/syscfg" $(GEN_OPTS__FLAG) "$<"
	@echo 'Finished building: "$<"'
	@echo ' '

build-1328704129: ../lab_f2837xd_launchpad.syscfg
	@echo 'SysConfig - building file: "$<"'
	"C:/ti/ccs2050/ccs/utils/sysconfig_1.27.0/sysconfig_cli.bat" -s "C:/ti/C2000Ware_26_01_00_00/.metadata/sdk.json" -b "/boards/LAUNCHXL_F28379D" --script "C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/lab_f2837xd_launchpad.syscfg" -o "syscfg" --compiler ccs
	@echo 'Finished building: "$<"'
	@echo ' '

syscfg/board.c: build-1328704129 ../lab_f2837xd_launchpad.syscfg
syscfg/board.h: build-1328704129
syscfg/board.cmd.genlibs: build-1328704129
syscfg/board.opt: build-1328704129
syscfg/board.json: build-1328704129
syscfg/pinmux.csv: build-1328704129
syscfg/c2000ware_libraries.cmd.genlibs: build-1328704129
syscfg/c2000ware_libraries.opt: build-1328704129
syscfg/c2000ware_libraries.c: build-1328704129
syscfg/c2000ware_libraries.h: build-1328704129
syscfg/clocktree.h: build-1328704129
syscfg: build-1328704129

syscfg/%.obj: ./syscfg/%.c $(GEN_OPTS) | $(GEN_FILES) $(GEN_MISC_FILES)
	@echo 'C2000 Compiler - building file: "$<"'
	"C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/bin/cl2000" -v28 -ml -mt --cla_support=cla2 --float_support=fpu32 --tmu_support=tmu0 --vcu_support=vcu2 -Ooff --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test" --include_path="C:/ti/C2000Ware_26_01_00_00" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/device" --include_path="C:/ti/C2000Ware_26_01_00_00/driverlib/f2837xd/driverlib/" --include_path="C:/ti/ccs2050/ccs/tools/compiler/ti-cgt-c2000_25.11.0.LTS/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/headers/include" --include_path="C:/Users/Debarshi Das/Documents/ccs/C2000Ware_26_01_00_00/device_support/f2837xd/common/include" --define=DEBUG --define=CPU1 --define=RAM --diag_suppress=10063 --diag_warning=225 --diag_wrap=off --display_error_number --gen_func_subsections=on --abi=eabi --preproc_with_compile --preproc_dependency="syscfg/$(basename $(<F)).d_raw" --include_path="C:/Users/ramezanz/Desktop/epwm/Double_Pulse_Test/CPU1_RAM/syscfg" --obj_directory="syscfg" $(GEN_OPTS__FLAG) "$<"
	@echo 'Finished building: "$<"'
	@echo ' '


