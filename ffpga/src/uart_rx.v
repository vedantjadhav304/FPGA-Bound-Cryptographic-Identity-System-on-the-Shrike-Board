module uart_rx #(
    parameter CLK = 50_000_000,
    parameter BAUD_RATE = 115200
)(
    input        i_Clock,
    input        i_RX_Serial,
    output       o_RX_DV,
    output [7:0] o_RX_Byte
);

localparam CLOCKS_PER_BIT = CLK / BAUD_RATE;

localparam IDLE         = 3'b000;
localparam RX_START_BIT = 3'b001;
localparam RX_DATA_BITS = 3'b010;
localparam RX_STOP_BIT  = 3'b011;
localparam CLEANUP      = 3'b100;

reg [$clog2(CLOCKS_PER_BIT):0] r_Clock_Count = 0;
reg [2:0] r_Bit_Index = 0;
reg [7:0] r_RX_Byte = 0;
reg r_RX_DV = 0;
reg [2:0] r_SM_Main = IDLE;

always @(posedge i_Clock) begin
    case (r_SM_Main)

    IDLE: begin
        r_RX_DV <= 0;
        r_Clock_Count <= 0;
        r_Bit_Index <= 0;

        if (i_RX_Serial == 0)
            r_SM_Main <= RX_START_BIT;
    end

    RX_START_BIT: begin
        if (r_Clock_Count == (CLOCKS_PER_BIT/2)) begin
            if (i_RX_Serial == 0) begin
                r_Clock_Count <= 0;
                r_SM_Main <= RX_DATA_BITS;
            end else
                r_SM_Main <= IDLE;
        end else
            r_Clock_Count <= r_Clock_Count + 1;
    end

    RX_DATA_BITS: begin
        if (r_Clock_Count < CLOCKS_PER_BIT-1) begin
            r_Clock_Count <= r_Clock_Count + 1;
        end else begin
            r_Clock_Count <= 0;
            r_RX_Byte[r_Bit_Index] <= i_RX_Serial;

            if (r_Bit_Index < 7)
                r_Bit_Index <= r_Bit_Index + 1;
            else begin
                r_Bit_Index <= 0;
                r_SM_Main <= RX_STOP_BIT;
            end
        end
    end

    RX_STOP_BIT: begin
        if (r_Clock_Count < CLOCKS_PER_BIT-1)
            r_Clock_Count <= r_Clock_Count + 1;
        else begin
            r_RX_DV <= 1;
            r_Clock_Count <= 0;
            r_SM_Main <= CLEANUP;
        end
    end

    CLEANUP: begin
        r_SM_Main <= IDLE;
        r_RX_DV <= 0;
    end

    default: r_SM_Main <= IDLE;

    endcase
end

assign o_RX_Byte = r_RX_Byte;
assign o_RX_DV   = r_RX_DV;

endmodule