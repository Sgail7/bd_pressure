#include "main.h"
#include "bdp_usb.h"
#include <assert.h>
#include <string.h>
USART_TypeDef test_usart;
SYSCFG_TypeDef test_syscfg;
GPIO_InitTypeDef test_gpio;
TIM_HandleTypeDef htim14 = {(void *)14};
volatile unsigned int tim14_n;
extern void USART1_IRQHandler(void);
extern void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim);
int main(void)
{
    unsigned i;
    char data[200];
    TIM_HandleTypeDef other = {(void *)3};
    bdp_uart_init();
    assert(test_usart.BRR == 1250);
    assert(test_syscfg.CFGR1 == 24);
    assert(test_gpio.Pin == (GPIO_PIN_9 | GPIO_PIN_10));
    HAL_TIM_PeriodElapsedCallback(&other); assert(tim14_n == 0);
    HAL_TIM_PeriodElapsedCallback(&htim14); assert(tim14_n == 1);
    assert(bdp_uart_send("abc", 3, 1));
    for (i = 0; i < 3; i++) {
        test_usart.ISR = USART_ISR_TXE_TXFNF;
        USART1_IRQHandler(); assert(test_usart.TDR == (unsigned)"abc"[i]);
    }
    USART1_IRQHandler();
    assert(!(test_usart.CR1 & USART_CR1_TXEIE_TXFNFIE));
    memset(data, 'X', sizeof(data));
    assert(!bdp_uart_send(data, sizeof(data), 0)); /* reserve reply capacity */
    assert(bdp_uart_drops == 1);
    assert(bdp_uart_send(data, sizeof(data), 1));
    assert(!bdp_uart_send(data, sizeof(data), 1)); /* never block when full */
    for (i = 0; i < 201; i++) { test_usart.ISR = USART_ISR_TXE_TXFNF; USART1_IRQHandler(); }
    for (i = 0; i < 20; i++) {
        test_usart.ISR = USART_ISR_RXNE_RXFNE; test_usart.RDR = i;
        USART1_IRQHandler(); assert(bdp_uart_get() == (int)i);
    }
    assert(bdp_uart_get() == -1);
    for (i = 0; i < 64; i++) {
        test_usart.ISR = USART_ISR_RXNE_RXFNE; test_usart.RDR = i;
        USART1_IRQHandler();
    }
    assert(bdp_uart_get() == -2); /* overflow discards partial command */
    assert(bdp_uart_get() == -1);
    assert(bdp_uart_errors == 1);
    test_usart.ISR = USART_ISR_FE; USART1_IRQHandler();
    assert(bdp_uart_get() == -2);
    assert(bdp_uart_errors == 2);
    return 0;
}
