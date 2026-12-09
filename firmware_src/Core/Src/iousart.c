/* Nonblocking hardware UART on factory CH340E pins.
 * STM32C011F6: physical PA11/12 -> logical PA9/10, USART1 AF1.
 * One producer/consumer per ring. No sensor work or parsing in IRQ.
 */
#include "main.h"
#include "bdp_usb.h"

#define RX_SIZE 64u
#define TX_SIZE 256u
static volatile uint8_t rx[RX_SIZE], tx[TX_SIZE];
static volatile uint8_t rx_head, rx_tail, tx_head, tx_tail, rx_fault;
volatile uint16_t bdp_uart_errors, bdp_uart_drops;

/* Preserve upstream 2 ms baseline-maintenance clock. TIM3 bit-bang RX is
 * gone, but TIM14 must still advance the probe's auto-baseline scheduler. */
extern TIM_HandleTypeDef htim14;
extern volatile unsigned int tim14_n;
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
    if (htim->Instance == htim14.Instance) tim14_n++;
}

void bdp_uart_init(void)
{
    GPIO_InitTypeDef pin = {0};
    __HAL_RCC_SYSCFG_CLK_ENABLE();
    __HAL_RCC_USART1_CLK_ENABLE();
    /* RM0490 PA11_RMP / PA12_RMP: pad becomes PA9 / PA10. */
    SET_BIT(SYSCFG->CFGR1, SYSCFG_CFGR1_PA11_RMP | SYSCFG_CFGR1_PA12_RMP);
    HAL_NVIC_DisableIRQ(EXTI4_15_IRQn);
    pin.Pin = GPIO_PIN_9 | GPIO_PIN_10;
    pin.Mode = GPIO_MODE_AF_PP;
    pin.Pull = GPIO_PULLUP;
    pin.Speed = GPIO_SPEED_FREQ_HIGH;
    pin.Alternate = GPIO_AF1_USART1;
    HAL_GPIO_Init(GPIOA, &pin);
    USART1->CR1 = 0;
    USART1->CR2 = 0;
    USART1->CR3 = USART_CR3_EIE;
    USART1->BRR = HAL_RCC_GetPCLK1Freq() / 38400u;
    USART1->ICR = USART_ICR_ORECF | USART_ICR_FECF | USART_ICR_NECF;
    USART1->CR1 = USART_CR1_UE | USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE_RXFNEIE;
    HAL_NVIC_SetPriority(USART1_IRQn, 1, 0);
    HAL_NVIC_EnableIRQ(USART1_IRQn);
}
void USART1_IRQHandler(void)
{
    uint32_t flags = USART1->ISR;
    if (flags & (USART_ISR_ORE | USART_ISR_FE | USART_ISR_NE)) {
        USART1->ICR = USART_ICR_ORECF | USART_ICR_FECF | USART_ICR_NECF;
        if (bdp_uart_errors != 0xffff) bdp_uart_errors++;
        rx_fault = 1;
    }
    if (flags & USART_ISR_RXNE_RXFNE) {
        uint8_t c = (uint8_t)USART1->RDR;
        uint8_t next = (rx_head + 1u) & (RX_SIZE - 1u);
        if (next == rx_tail) {
            if (bdp_uart_errors != 0xffff) bdp_uart_errors++;
            rx_fault = 1;
        } else { rx[rx_head] = c; rx_head = next; }
    }
    if ((USART1->CR1 & USART_CR1_TXEIE_TXFNFIE) && (flags & USART_ISR_TXE_TXFNF)) {
        if (tx_tail == tx_head) USART1->CR1 &= ~USART_CR1_TXEIE_TXFNFIE;
        else { USART1->TDR = tx[tx_tail]; tx_tail++; }
    }
}
int bdp_uart_get(void)
{
    uint8_t c;
    uint32_t primask = __get_PRIMASK();
    __disable_irq();
    if (rx_fault) {
        rx_fault = 0; rx_tail = rx_head;
        __set_PRIMASK(primask);
        return -2; /* parser must discard partial command */
    }
    if (rx_tail == rx_head) { __set_PRIMASK(primask); return -1; }
    c = rx[rx_tail]; rx_tail = (rx_tail + 1u) & (RX_SIZE - 1u);
    __set_PRIMASK(primask);
    return c;
}
int bdp_uart_send(const char *data, unsigned len, int priority)
{
    unsigned free = (uint8_t)(tx_tail - tx_head - 1u), i;
    /* Keep room for a full framed reply even during raw/log output. */
    if (len > free || (!priority && free - len < 96u)) {
        if (bdp_uart_drops != 0xffff) bdp_uart_drops++;
        return 0;
    }
    for (i = 0; i < len; i++) { tx[tx_head] = (uint8_t)data[i]; tx_head++; }
    USART1->CR1 |= USART_CR1_TXEIE_TXFNFIE;
    return 1;
}
