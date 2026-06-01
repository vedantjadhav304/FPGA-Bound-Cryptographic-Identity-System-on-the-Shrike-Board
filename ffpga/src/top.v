(* top *)
module top #(
    parameter CLK = 50_000_000,
    parameter BAUD_RATE = 115200
)(
    (* iopad_external_pin, clkbuf_inhibit *) input  clk,
    (* iopad_external_pin *) output clk_en,
    (* iopad_external_pin *) input  rst,
    (* iopad_external_pin *) input  rx,
    (* iopad_external_pin *) output tx,
    (* iopad_external_pin *) output tx_en,

    // ── Native BRAM0 interface (hardware ports) ──────────────
    output            BRAM0_RCLK,
    output            BRAM0_RCLKInv,
    output            BRAM0_nRCLKEN,
    output            BRAM0_nREN,
    output reg  [8:0] BRAM0_RADDR,
    input       [7:0] BRAM0_RDATA,
    output            BRAM0_WCLK,
    output            BRAM0_WCLKInv,
    output            BRAM0_nWCLKEN,
    output reg        BRAM0_nWEN,
    output reg  [8:0] BRAM0_WADDR,
    output reg  [7:0] BRAM0_WDATA
);

assign clk_en = 1'b1;
assign tx_en  = 1'b1;

// ============================================================
//  BRAM0 — Native SLG47910V Hardware Block RAM
// ============================================================
assign BRAM0_RCLK    = clk;
assign BRAM0_RCLKInv = 1'b0;
assign BRAM0_nRCLKEN = 1'b0;
assign BRAM0_nREN    = 1'b0;
assign BRAM0_WCLK    = clk;
assign BRAM0_WCLKInv = 1'b0;
assign BRAM0_nWCLKEN = 1'b0;

localparam PUF_DEPTH = 256;

// ============================================================
//  UART RX
// ============================================================
wire [7:0] rx_data;
wire       rx_valid;

reg rx_d1, rx_d2;
always @(posedge clk) begin
    rx_d1 <= rx;
    rx_d2 <= rx_d1;
end

uart_rx #(
    .CLK(CLK),
    .BAUD_RATE(BAUD_RATE)
) U_uart_rx (
    .i_Clock(clk),
    .i_RX_Serial(rx_d2),
    .o_RX_DV(rx_valid),
    .o_RX_Byte(rx_data)
);

// ============================================================
//  UART TX
// ============================================================
wire tx_done;
reg [7:0] tx_data;
reg       tx_start;

uart_tx #(
    .IN_CLK_HZ(CLK),
    .DATA_FRAME(8),
    .BAUD_RATE(BAUD_RATE),
    .OVERSAMPLING_MODE(16),
    .STOP_BIT(1),
    .LSB(1'b0)
) U_uart_tx (
    .i_clk(clk),
    .i_rst(rst),
    .o_tx(tx),
    .i_tx_data(tx_data),
    .i_tx_start(tx_start),
    .o_tx_done(tx_done)
);

// ============================================================
//  SPN Hash Core — FPGA Hardware Hash
//  Uses deterministic SPN for hardware hashing
// ============================================================
reg  [31:0] hash_challenge;
reg         hash_trigger;
wire [3:0]  hash_response;
wire        hash_valid;

spn_hash_core U_spn_hash_core (
    .clk(clk),
    .rst(rst),
    .challenge(hash_challenge),
    .trigger(hash_trigger),
    .response(hash_response),
    .valid(hash_valid)
);

// ============================================================
//  Controller FSM
//  Commands:
//    0x01, 0x02 — Read BRAM (256 bytes + markers)
//    0x03       — Dummy BRAM write
//    0x04       — Arbiter PUF challenge (send 4 bytes, get 1 byte)
// ============================================================
localparam S_IDLE         = 4'd0;
localparam S_RD_BRAM      = 4'd1;
localparam S_LATCH        = 4'd2;
localparam S_TX_START     = 4'd3;
localparam S_TX_WAIT_HI   = 4'd4;
localparam S_TX_WAIT_LOW  = 4'd5;
localparam S_NEXT         = 4'd6;
localparam S_HASH_RECV     = 4'd7;   // receive 4 challenge bytes
localparam S_HASH_RUN      = 4'd8;   // trigger arbiter, wait for valid
localparam S_HASH_TX       = 4'd9;   // transmit response byte
localparam S_HASH_TX_WAIT  = 4'd10;  // wait for TX done to go low

reg [3:0] state;
reg [8:0] addr_cnt;
reg [1:0] phase;
reg [1:0] hash_byte_cnt;    // counts 0..3 challenge bytes received

always @(posedge clk) begin
    if (rst) begin
        state         <= S_IDLE;
        addr_cnt      <= 9'd0;
        phase         <= 2'd0;
        tx_start      <= 1'b0;
        tx_data       <= 8'd0;
        BRAM0_RADDR   <= 9'd0;
        BRAM0_nWEN    <= 1'b1;
        BRAM0_WADDR   <= 9'd0;
        BRAM0_WDATA   <= 8'd0;
        hash_challenge <= 32'd0;
        hash_trigger   <= 1'b0;
        hash_byte_cnt  <= 2'd0;
    end else begin
        BRAM0_nWEN  <= 1'b1;
        hash_trigger <= 1'b0;      // default: trigger off

        case (state)

        // ── IDLE: wait for command ────────────────────────────
        S_IDLE: begin
            tx_start <= 1'b0;
            if (rx_valid) begin
                if (rx_data == 8'h01 || rx_data == 8'h02) begin
                    addr_cnt    <= 9'd0;
                    phase       <= 2'd0;
                    BRAM0_RADDR <= 9'd0;
                    state       <= S_RD_BRAM;
                end else if (rx_data == 8'h03) begin
                    BRAM0_WADDR <= 9'd0;
                    BRAM0_WDATA <= 8'hFF;
                    BRAM0_nWEN  <= 1'b0;
                end else if (rx_data == 8'h04) begin
                    // Hash Core command: expect 4 challenge bytes
                    hash_byte_cnt <= 2'd0;
                    state        <= S_HASH_RECV;
                end
            end
        end

        // ── BRAM read path (existing) ─────────────────────────
        S_RD_BRAM: begin
            BRAM0_RADDR <= addr_cnt;
            state       <= S_LATCH;
        end

        S_LATCH: begin
            state <= S_TX_START;
        end

        S_TX_START: begin
            case (phase)
                2'd0:    tx_data <= BRAM0_RDATA;
                2'd1:    tx_data <= 8'hAA;
                2'd2:    tx_data <= 8'h55;
                default: tx_data <= 8'h00;
            endcase
            tx_start <= 1'b1;
            state    <= S_TX_WAIT_HI;
        end

        S_TX_WAIT_HI: begin
            tx_start <= 1'b0;
            if (tx_done)
                state <= S_TX_WAIT_LOW;
        end

        S_TX_WAIT_LOW: begin
            if (!tx_done)
                state <= S_NEXT;
        end

        S_NEXT: begin
            case (phase)
                2'd0: begin
                    if (addr_cnt == PUF_DEPTH - 1) begin
                        phase <= 2'd1;
                        state <= S_TX_START;
                    end else begin
                        addr_cnt <= addr_cnt + 1;
                        state    <= S_RD_BRAM;
                    end
                end
                2'd1: begin
                    phase <= 2'd2;
                    state <= S_TX_START;
                end
                2'd2: begin
                    state <= S_IDLE;
                end
                default: state <= S_IDLE;
            endcase
        end

        // ── Arbiter PUF path ──────────────────────────────────
        S_HASH_RECV: begin
            // Receive 4 bytes of challenge data via UART
            if (rx_valid) begin
                case (hash_byte_cnt)
                    2'd0: hash_challenge[7:0]   <= rx_data;
                    2'd1: hash_challenge[15:8]  <= rx_data;
                    2'd2: hash_challenge[23:16] <= rx_data;
                    2'd3: hash_challenge[31:24] <= rx_data;
                endcase

                if (hash_byte_cnt == 2'd3) begin
                    // All 4 bytes received — trigger the arbiter
                    hash_trigger <= 1'b1;
                    state       <= S_HASH_RUN;
                end else begin
                    hash_byte_cnt <= hash_byte_cnt + 1;
                end
            end
        end

        S_HASH_RUN: begin
            // Wait for hash core to produce valid response
            if (hash_valid) begin
                tx_data  <= {4'b0, hash_response};  // 4 hash bits in low nibble
                tx_start <= 1'b1;
                state    <= S_HASH_TX;
            end
        end

        S_HASH_TX: begin
            tx_start <= 1'b0;
            if (tx_done)
                state <= S_HASH_TX_WAIT;
        end

        S_HASH_TX_WAIT: begin
            if (!tx_done)
                state <= S_IDLE;
        end

        default: state <= S_IDLE;

        endcase
    end
end

endmodule