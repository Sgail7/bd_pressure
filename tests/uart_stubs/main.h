#ifndef TEST_MAIN_H
#define TEST_MAIN_H
/* Native UART/ring logic test only; NOT electrical/STM32 register validation. */
#include <stdint.h>
typedef struct { volatile uint32_t CR1, CR2, CR3, BRR, ICR, ISR, RDR, TDR; } USART_TypeDef;
typedef struct { uint32_t CFGR1; } SYSCFG_TypeDef;
typedef struct { void *Instance; } TIM_HandleTypeDef;
typedef struct { uint32_t Pin, Mode, Pull, Speed, Alternate; } GPIO_InitTypeDef;
extern USART_TypeDef test_usart;
extern SYSCFG_TypeDef test_syscfg;
extern GPIO_InitTypeDef test_gpio;
#define USART1 (&test_usart)
#define SYSCFG (&test_syscfg)
#define GPIOA ((void *)1)
#define __HAL_RCC_SYSCFG_CLK_ENABLE() ((void)0)
#define __HAL_RCC_USART1_CLK_ENABLE() ((void)0)
#define SET_BIT(reg, bits) ((reg) |= (bits))
#define SYSCFG_CFGR1_PA11_RMP 8u
#define SYSCFG_CFGR1_PA12_RMP 16u
#define EXTI4_15_IRQn 7
#define USART1_IRQn 27
#define GPIO_PIN_9 512u
#define GPIO_PIN_10 1024u
#define GPIO_MODE_AF_PP 2u
#define GPIO_PULLUP 1u
#define GPIO_SPEED_FREQ_HIGH 3u
#define GPIO_AF1_USART1 1u
#define USART_CR3_EIE 1u
#define USART_CR1_UE 1u
#define USART_CR1_TE 8u
#define USART_CR1_RE 4u
#define USART_CR1_RXNEIE_RXFNEIE 32u
#define USART_CR1_TXEIE_TXFNFIE 128u
#define USART_ISR_ORE 8u
#define USART_ISR_FE 2u
#define USART_ISR_NE 4u
#define USART_ISR_RXNE_RXFNE 32u
#define USART_ISR_TXE_TXFNF 128u
#define USART_ICR_ORECF 8u
#define USART_ICR_FECF 2u
#define USART_ICR_NECF 4u
static inline void HAL_NVIC_DisableIRQ(int irq) { (void)irq; }
static inline void HAL_NVIC_EnableIRQ(int irq) { (void)irq; }
static inline void HAL_NVIC_SetPriority(int irq, int a, int b) { (void)irq; (void)a; (void)b; }
static inline void HAL_GPIO_Init(void *port, GPIO_InitTypeDef *p) { (void)port; test_gpio = *p; }
static inline uint32_t HAL_RCC_GetPCLK1Freq(void) { return 48000000u; }
static inline uint32_t __get_PRIMASK(void) { return 0; }
static inline void __disable_irq(void) {}
static inline void __set_PRIMASK(uint32_t mask) { (void)mask; }
#endif
