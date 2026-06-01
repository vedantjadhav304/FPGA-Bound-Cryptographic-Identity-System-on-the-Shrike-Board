// ============================================================
//  FPGA Hardware Hash Accelerator — Challenge-Response Transform
//
//  Multi-round XOR scrambler that computes a non-linear
//  transformation of the challenge input using the FPGA's
//  LUT fabric. The response depends on both the challenge
//  and the specific deterministic SPN algorithm.
// ============================================================

module spn_hash_core (
    input             clk,
    input             rst,
    input      [31:0] challenge,
    input             trigger,
    output reg  [3:0] response,
    output reg        valid
);

    reg [7:0] state;
    reg [2:0] round;
    reg       running;

    // ── Substitution: non-linear byte transform ───────────────
    // Uses AND gates to create non-linearity that Yosys
    // cannot simplify. Each output bit depends on multiple
    // state bits AND round-dependent challenge bits.
    wire [3:0] rk = (round == 3'd0) ? challenge[3:0]   :
                     (round == 3'd1) ? challenge[7:4]   :
                     (round == 3'd2) ? challenge[11:8]  :
                     (round == 3'd3) ? challenge[15:12] :
                     (round == 3'd4) ? challenge[19:16] :
                     (round == 3'd5) ? challenge[23:20] :
                     (round == 3'd6) ? challenge[27:24] :
                                       challenge[31:28];

    wire [7:0] next_state;
    assign next_state[7] = (state[5] & state[2]) ^ state[0] ^ rk[0];
    assign next_state[6] = (state[7] & state[3]) ^ state[1] ^ rk[1];
    assign next_state[5] = (state[6] & state[4]) ^ state[2] ^ rk[2];
    assign next_state[4] = (state[0] & state[5]) ^ state[3] ^ rk[3];
    assign next_state[3] = (state[1] ^ state[7]) ^ (state[4] & rk[0]);
    assign next_state[2] = (state[3] ^ state[6]) ^ (state[5] & rk[1]);
    assign next_state[1] = (state[4] ^ state[0]) ^ (state[6] & rk[2]);
    assign next_state[0] = (state[2] ^ state[1]) ^ (state[7] & rk[3]);

    // ── Permutation: rotate + XOR ─────────────────────────────
    wire [7:0] rotl2 = {next_state[5:0], next_state[7:6]};
    wire [7:0] rotr3 = {next_state[2:0], next_state[7:3]};
    wire [7:0] mixed = rotl2 ^ rotr3;

    // ── 8-Round State Machine ─────────────────────────────────
    always @(posedge clk) begin
        if (rst) begin
            state    <= 8'd0;
            round    <= 3'd0;
            running  <= 1'b0;
            valid    <= 1'b0;
            response <= 4'd0;
        end else begin
            valid <= 1'b0;

            if (trigger && !running) begin
                // Initialize: XOR all challenge bytes + constant
                state   <= challenge[7:0] ^ challenge[15:8]
                         ^ challenge[23:16] ^ challenge[31:24] ^ 8'hA5;
                round   <= 3'd0;
                running <= 1'b1;
            end else if (running) begin
                // Each round: apply substitution + permutation
                state <= mixed;
                if (round == 3'd7) begin
                    // Done: capture response and signal valid
                    response <= mixed[3:0];
                    valid    <= 1'b1;
                    running  <= 1'b0;
                end
                round <= round + 1;
            end
        end
    end

endmodule
