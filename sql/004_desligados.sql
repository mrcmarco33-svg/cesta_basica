-- ============================================================
-- DESLIGADOS: quantidade de cestas e liberação no terminal
-- ============================================================
-- Antes, quem estava na aba "Cesta demitidos" só aparecia como
-- "COLABORADOR DEMITIDO" no terminal, sem liberação.
-- Agora cada desligado tem Cesta Normal / Cesta Especial (vindas da
-- planilha) e o terminal libera, baixa o estoque e registra no histórico.
--
-- Como usar: Supabase -> SQL Editor -> New query -> cole tudo -> Run.
-- Pode rodar mais de uma vez.

alter table public.demitidos add column if not exists cesta_normal   integer not null default 1;
alter table public.demitidos add column if not exists cesta_especial integer not null default 0;
alter table public.demitidos add column if not exists observacoes    text;

-- ------------------------------------------------------------
-- Liberação atômica do desligado: impede retirada dupla (mesmo com
-- dois terminais) e confere/baixa o estoque na mesma operação.
-- ------------------------------------------------------------
create or replace function public.liberar_cesta_demitido_rpc(
    p_demitido_id        bigint,
    p_tipo_identificacao text default 'CHAPA (DESLIGADO)'
) returns jsonb
language plpgsql
as $$
declare
    v_dem       public.demitidos%rowtype;
    v_normal    integer;
    v_especial  integer;
    v_est_n     integer;
    v_est_e     integer;
    v_agora     text := to_char(now() at time zone 'America/Manaus', 'DD/MM/YYYY HH24:MI:SS');
begin
    select * into v_dem from public.demitidos where id = p_demitido_id for update;

    if not found then
        return jsonb_build_object('sucesso', false, 'resultado', 'ERRO',
                                  'motivo', 'Desligado não localizado no período ativo.');
    end if;

    v_normal   := greatest(coalesce(v_dem.cesta_normal, 0), 0);
    v_especial := greatest(coalesce(v_dem.cesta_especial, 0), 0);

    -- Já retirou?
    if nullif(btrim(coalesce(v_dem.retirado::text, '')), '') is not null
       and upper(btrim(v_dem.retirado::text)) not in ('NÃO', 'NAO', 'N', '0', 'FALSE') then
        insert into public.historico (periodo_id, data_hora, tipo_identificacao, matricula, nome, setor,
                                      cesta_normal, cesta_especial, resultado, motivo)
        values (v_dem.periodo_id, v_agora, p_tipo_identificacao, v_dem.chapa, v_dem.nome, 'DESLIGADO',
                0, 0, 'DUPLICADO', 'Desligado já retirou em ' || coalesce(v_dem.data_hora::text, '-'));

        return jsonb_build_object('sucesso', false, 'resultado', 'DUPLICADO',
                                  'motivo', 'Retirada já realizada em ' || coalesce(v_dem.data_hora::text, '-') || '.',
                                  'data_hora', v_dem.data_hora,
                                  'nome', v_dem.nome, 'matricula', v_dem.chapa, 'setor', 'DESLIGADO');
    end if;

    -- Planilha sem cesta para este desligado.
    if v_normal = 0 and v_especial = 0 then
        insert into public.historico (periodo_id, data_hora, tipo_identificacao, matricula, nome, setor,
                                      cesta_normal, cesta_especial, resultado, motivo)
        values (v_dem.periodo_id, v_agora, p_tipo_identificacao, v_dem.chapa, v_dem.nome, 'DESLIGADO',
                0, 0, 'NEGADO', 'Desligado sem cesta indicada na planilha.');

        return jsonb_build_object('sucesso', false, 'resultado', 'NEGADO',
                                  'motivo', 'Desligado sem cesta indicada na planilha.',
                                  'nome', v_dem.nome, 'matricula', v_dem.chapa, 'setor', 'DESLIGADO');
    end if;

    -- Estoque (linha única id = 1, com o saldo atual).
    select coalesce(cesta_normal, 0), coalesce(cesta_especial, 0)
      into v_est_n, v_est_e
      from public.estoque where id = 1 for update;

    if v_est_n is null or v_est_n < v_normal or v_est_e < v_especial then
        insert into public.historico (periodo_id, data_hora, tipo_identificacao, matricula, nome, setor,
                                      cesta_normal, cesta_especial, resultado, motivo)
        values (v_dem.periodo_id, v_agora, p_tipo_identificacao, v_dem.chapa, v_dem.nome, 'DESLIGADO',
                0, 0, 'SEM_ESTOQUE', 'Estoque insuficiente para o desligado.');

        return jsonb_build_object('sucesso', false, 'resultado', 'SEM_ESTOQUE',
                                  'motivo', 'Estoque insuficiente para esta retirada.',
                                  'nome', v_dem.nome, 'matricula', v_dem.chapa, 'setor', 'DESLIGADO');
    end if;

    update public.estoque
       set cesta_normal = v_est_n - v_normal,
           cesta_especial = v_est_e - v_especial
     where id = 1;

    update public.demitidos
       set retirado = 'SIM',
           data_hora = v_agora
     where id = p_demitido_id;

    insert into public.historico (periodo_id, data_hora, tipo_identificacao, matricula, nome, setor,
                                  cesta_normal, cesta_especial, resultado, motivo)
    values (v_dem.periodo_id, v_agora, p_tipo_identificacao, v_dem.chapa, v_dem.nome, 'DESLIGADO',
            v_normal, v_especial, 'LIBERADO', 'Desligado');

    return jsonb_build_object('sucesso', true, 'resultado', 'LIBERADO',
                              'nome', v_dem.nome, 'matricula', v_dem.chapa, 'setor', 'DESLIGADO',
                              'cesta_normal', v_normal, 'cesta_especial', v_especial,
                              'data_hora', v_agora, 'desligado', true);
end;
$$;
