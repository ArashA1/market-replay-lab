using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using QuantConnect;
using QuantConnect.Data;
using QuantConnect.Data.Market;
using QuantConnect.Interfaces;
using QuantConnect.Orders;
using QuantConnect.Orders.Fees;
using QuantConnect.Orders.Slippage;
using QuantConnect.Securities;
using QuantConnect.Securities.Equity;

internal static class RealDataValidation
{
    private const string CaseSchema = "m7-real-data-lean-case-v4";
    private const string EvidenceSchema = "m7-real-data-lean-evidence-v4";
    private const decimal StartingCash = 100_000m;

    internal static string Execute(byte[] content)
    {
        var root = JsonNode.Parse(content, documentOptions: new JsonDocumentOptions
        {
            AllowTrailingCommas = false,
            CommentHandling = JsonCommentHandling.Disallow,
            MaxDepth = 64
        }) as JsonObject ?? throw new InvalidDataException("real-data case must be one object");
        RequireFields(root,
        [
            "commitment_digest", "core_benchmark", "core_strategy", "corporate_actions_digest",
            "decisions_digest", "frozen_universe", "holdout_identity", "raw_holdout_digest",
            "release_identity", "release_receipt_digest", "schema", "selected_configuration_id"
        ]);
        if (Text(root, "schema") != CaseSchema)
        {
            throw new InvalidDataException("unsupported real-data case schema");
        }
        ValidateUniverse(Object(root, "frozen_universe"));
        var caseDigest = Convert.ToHexString(SHA256.HashData(content)).ToLowerInvariant();
        var strategy = ExecutePortfolio(Object(root, "core_strategy"));
        var benchmark = ExecutePortfolio(Object(root, "core_benchmark"));
        var output = new JsonObject
        {
            ["benchmark"] = benchmark,
            ["case_digest"] = caseDigest,
            ["decisions_digest"] = Text(root, "decisions_digest"),
            ["schema"] = EvidenceSchema,
            ["strategy"] = strategy,
            ["unexplained_events"] = new JsonArray()
        };
        return CanonicalJson.Serialize(output);
    }

    private static JsonObject ExecutePortfolio(JsonObject source)
    {
        RequireFields(source,
        [
            "benchmark_instrument_id", "close_valuations", "corporate_actions",
            "evaluation_range", "fee_events", "fills", "frozen_universe_digest", "orders",
            "portfolio_role", "reported_round_trips", "reported_snapshots", "slippage_events"
        ]);
        StableId(source, "benchmark_instrument_id");
        var orders = Array(source, "orders").Select(item => Object(item)).ToArray();
        var actions = Array(source, "corporate_actions").Select(item => Object(item)).ToArray();
        var valuations = Array(source, "close_valuations").Select(item => Object(item)).ToArray();
        var evaluation = Array(source, "evaluation_range");
        if (evaluation.Count != 2)
        {
            throw new InvalidDataException("real-data evaluation range is invalid");
        }
        var start = Integer(evaluation, 0);
        var end = Integer(evaluation, 1);
        if (start < 0 || end >= 500 || start > end)
        {
            throw new InvalidDataException("real-data evaluation range is invalid");
        }

        var fills = new JsonArray();
        var fees = new JsonArray();
        var slippage = new JsonArray();
        var fillPrice = new Dictionary<string, decimal>(StringComparer.Ordinal);
        var feeByOrder = new Dictionary<string, decimal>(StringComparer.Ordinal);
        foreach (var order in orders)
        {
            RequireFields(order,
            [
                "base_execution_price", "decision_id", "event", "order_id", "quantity",
                "reference_volume", "session_index", "side", "slippage_reference_price",
                "stable_instrument_id"
            ]);
            var orderId = Text(order, "order_id");
            var stableId = StableId(order, "stable_instrument_id");
            var quantity = Integer(order, "quantity");
            var referenceVolume = Integer(order, "reference_volume");
            var basePrice = DecimalText(order, "base_execution_price");
            var referencePrice = DecimalText(order, "slippage_reference_price");
            if (quantity <= 0 || referenceVolume <= 0 || basePrice <= 0m || referencePrice <= 0m)
            {
                throw new InvalidDataException("real-data order references are invalid");
            }
            var (security, leanOrder) = CreateLeanOrder(
                stableId, quantity, referenceVolume, referencePrice, Text(order, "side"));
            var slippageModel = new VolumeShareSlippageModel(0.025m, 0.1m);
            var perShare = slippageModel.GetSlippageApproximation(security, leanOrder);
            var expectedShare = Round18(
                referencePrice * 0.1m * DecimalMath.Min((decimal)quantity / referenceVolume, 0.025m)
                * DecimalMath.Min((decimal)quantity / referenceVolume, 0.025m));
            if (Round18(perShare) != expectedShare)
            {
                throw new InvalidDataException("LEAN slippage mechanics differ from the fixed model");
            }
            var execution = Round18(
                basePrice + (Text(order, "side") == "BUY" ? expectedShare : -expectedShare));
            security.SetMarketPrice(new TradeBar(
                DateTime.UtcNow.Date, security.Symbol, execution, execution, execution, execution,
                referenceVolume, Time.OneDay));
            var feeModel = new InteractiveBrokersFeeModel(0m, 0m);
            var leanFee = feeModel.GetOrderFee(new OrderFeeParameters(security, leanOrder)).Value.Amount;
            var expectedFee = Round18(DecimalMath.Min(
                DecimalMath.Max(quantity * 0.005m, 1m), execution * quantity * 0.01m));
            if (Round18(leanFee) != expectedFee)
            {
                throw new InvalidDataException("LEAN fee mechanics differ from the fixed model");
            }
            fillPrice.Add(orderId, execution);
            feeByOrder.Add(orderId, expectedFee);
            fills.Add(new JsonObject
            {
                ["event"] = Text(order, "event"),
                ["execution_price"] = D18(execution),
                ["fill_id"] = $"lean-fill-{orderId}",
                ["order_id"] = orderId,
                ["quantity"] = quantity,
                ["session_index"] = Integer(order, "session_index"),
                ["side"] = Text(order, "side"),
                ["stable_instrument_id"] = stableId
            });
            fees.Add(new JsonObject { ["amount"] = D18(expectedFee), ["order_id"] = orderId });
            slippage.Add(new JsonObject
            {
                ["amount"] = D18(Round18(expectedShare * quantity)), ["order_id"] = orderId
            });
        }

        var snapshots = new JsonArray();
        var trips = new JsonArray();
        var cash = StartingCash;
        var holdings = new Dictionary<string, int>(StringComparer.Ordinal);
        var entries = new Dictionary<string, string>(StringComparer.Ordinal);
        var valuationBySession = valuations.GroupBy(value => Integer(value, "session_index"))
            .ToDictionary(
                group => group.Key,
                group => group.ToDictionary(
                    value => StableId(value, "stable_instrument_id"),
                    value => DecimalText(value, "raw_close"), StringComparer.Ordinal));
        var actionsBySession = actions.GroupBy(value => Integer(value, "session_index"))
            .ToDictionary(group => group.Key, group => group.OrderBy(ActionOrder).ToArray());
        var ordersBySession = orders.GroupBy(value => Integer(value, "session_index"))
            .ToDictionary(
                group => group.Key,
                group => group.OrderBy(value => Text(value, "event") == "ENTRY" ? 0 : 1)
                    .ThenBy(value => StableId(value, "stable_instrument_id"), StringComparer.Ordinal)
                    .ThenBy(value => Text(value, "order_id"), StringComparer.Ordinal).ToArray());
        for (var session = start; session <= end; session++)
        {
            foreach (var action in actionsBySession.GetValueOrDefault(session, []))
            {
                ApplyAction(action, holdings, ref cash);
            }
            foreach (var order in ordersBySession.GetValueOrDefault(session, []))
            {
                var orderId = Text(order, "order_id");
                var stableId = StableId(order, "stable_instrument_id");
                var quantity = Integer(order, "quantity");
                var value = fillPrice[orderId] * quantity;
                if (Text(order, "event") == "ENTRY")
                {
                    if (holdings.GetValueOrDefault(stableId) != 0)
                    {
                        throw new InvalidDataException("LEAN entry found an open stable position");
                    }
                    cash -= value;
                    holdings[stableId] = quantity;
                    entries.Add(stableId, orderId);
                }
                else
                {
                    if (holdings.GetValueOrDefault(stableId) != quantity)
                    {
                        throw new InvalidDataException("LEAN exit did not close its stable position");
                    }
                    cash += value;
                    holdings[stableId] = 0;
                    trips.Add(new JsonObject
                    {
                        ["entry_order_id"] = entries[stableId],
                        ["exit_order_id"] = orderId,
                        ["stable_instrument_id"] = stableId
                    });
                    entries.Remove(stableId);
                }
                cash -= feeByOrder[orderId];
            }
            if (!valuationBySession.TryGetValue(session, out var closes))
            {
                throw new InvalidDataException("LEAN accounting lacks a completed-session close");
            }
            decimal equity = cash;
            var held = new JsonArray();
            foreach (var item in holdings.Where(item => item.Value > 0).OrderBy(item => item.Key))
            {
                if (!closes.TryGetValue(item.Key, out var close))
                {
                    throw new InvalidDataException("LEAN held position lacks a close valuation");
                }
                equity += close * item.Value;
                held.Add(new JsonArray(item.Key, item.Value));
            }
            snapshots.Add(new JsonObject
            {
                ["cash"] = D18(cash),
                ["holdings"] = held,
                ["portfolio_equity"] = D18(equity),
                ["session_index"] = session
            });
        }
        if (holdings.Any(item => item.Value > 0) || entries.Count != 0)
        {
            throw new InvalidDataException("LEAN accounting ended with an open position");
        }
        var result = source.DeepClone().AsObject();
        result["fills"] = fills;
        result["fee_events"] = fees;
        result["slippage_events"] = slippage;
        result["reported_snapshots"] = snapshots;
        result["reported_round_trips"] = trips;
        return result;
    }

    private static (Equity Security, Order Order) CreateLeanOrder(
        string stableId, int quantity, int volume, decimal price, string side)
    {
        var ticker = $"R{Convert.ToHexString(SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(stableId)))[..8]}";
        var symbol = new Symbol(
            SecurityIdentifier.GenerateEquity(new DateTime(2020, 1, 2), ticker, Market.USA), ticker);
        var config = new SubscriptionDataConfig(
            typeof(TradeBar), symbol, Resolution.Minute, TimeZones.NewYork, TimeZones.NewYork,
            false, false, false, false, TickType.Trade, true, DataNormalizationMode.Raw);
        var security = new Equity(
            ExchangeHours(), config, new Cash(Currencies.USD, 0m, 1m),
            SymbolProperties.GetDefault(Currencies.USD),
            new IdentityCurrencyConverter(Currencies.USD),
            RegisteredSecurityDataTypesProvider.Null, Exchange.ARCA);
        security.SetMarketPrice(new TradeBar(
            DateTime.UtcNow.Date, symbol, price, price, price, price, volume, Time.OneMinute));
        var signedQuantity = side == "BUY" ? quantity : -quantity;
        if (side is not ("BUY" or "SELL"))
        {
            throw new InvalidDataException("real-data order side is invalid");
        }
        return (security, new MarketOrder(symbol, signedQuantity, DateTime.UtcNow));
    }

    private static SecurityExchangeHours ExchangeHours()
    {
        var hours = Enum.GetValues<DayOfWeek>().ToDictionary(
            day => day,
            day => day is DayOfWeek.Saturday or DayOfWeek.Sunday
                ? LocalMarketHours.ClosedAllDay(day)
                : new LocalMarketHours(day, new TimeSpan(9, 30, 0), new TimeSpan(16, 0, 0)));
        return new SecurityExchangeHours(
            TimeZones.NewYork, [], hours, new Dictionary<DateTime, TimeSpan>(),
            new Dictionary<DateTime, TimeSpan>(), []);
    }

    private static void ApplyAction(
        JsonObject action, Dictionary<string, int> holdings, ref decimal cash)
    {
        var stableId = StableId(action, "stable_instrument_id");
        var quantity = holdings.GetValueOrDefault(stableId);
        switch (Text(action, "action_type"))
        {
            case "SPLIT":
                var split = DecimalText(action, "split_ratio");
                var exact = quantity * split;
                if (exact != decimal.Floor(exact))
                {
                    throw new InvalidDataException("LEAN split requires exact whole-share economics");
                }
                holdings[stableId] = decimal.ToInt32(exact);
                break;
            case "CASH_DIVIDEND":
                cash += quantity * DecimalText(action, "cash_amount_per_share");
                break;
            case "TICKER_CHANGE":
                break;
            case "CASH_IN_LIEU":
                throw new InvalidDataException("standalone cash-in-lieu is unexplained");
            case "DELISTING":
                if (quantity != 0)
                {
                    throw new InvalidDataException("held delisting is unexplained");
                }
                break;
            default:
                throw new InvalidDataException("real-data corporate action type is invalid");
        }
    }

    private static int ActionOrder(JsonObject value) => Text(value, "action_type") switch
    {
        "SPLIT" => 0,
        "CASH_DIVIDEND" => 1,
        "TICKER_CHANGE" => 2,
        "DELISTING" => 3,
        "CASH_IN_LIEU" => 4,
        _ => throw new InvalidDataException("real-data corporate action type is invalid")
    };

    private static void RequireFields(JsonObject value, IEnumerable<string> fields)
    {
        if (!value.Select(item => item.Key).Order(StringComparer.Ordinal)
            .SequenceEqual(fields.Order(StringComparer.Ordinal)))
        {
            throw new InvalidDataException("real-data object fields are invalid");
        }
    }

    private static void ValidateUniverse(JsonObject value)
    {
        RequireFields(value,
        [
            "benchmark_instrument_id", "selected_instrument_ids", "session_index"
        ]);
        var selected = Array(value, "selected_instrument_ids");
        if (selected.Count != 50 || Integer(value, "session_index") != 19)
        {
            throw new InvalidDataException("real-data frozen universe is invalid");
        }
        var identities = selected.Select(StableId).ToArray();
        var benchmark = StableId(value, "benchmark_instrument_id");
        if (identities.Distinct(StringComparer.Ordinal).Count() != 50
            || identities.Contains(benchmark, StringComparer.Ordinal))
        {
            throw new InvalidDataException("real-data frozen universe identities are invalid");
        }
    }

    private static string StableId(JsonNode? value)
    {
        var result = value?.GetValue<string>()
            ?? throw new InvalidDataException("stable identity must be text");
        return ValidateStableId(result);
    }

    private static string StableId(JsonObject value, string name)
        => ValidateStableId(Text(value, name));

    private static string ValidateStableId(string value)
    {
        const string Prefix = "sid-v1-";
        if (value.Length != Prefix.Length + 64
            || !value.StartsWith(Prefix, StringComparison.Ordinal)
            || value[Prefix.Length..].Any(character => character is not
                (>= '0' and <= '9' or >= 'a' and <= 'f')))
        {
            throw new InvalidDataException("stable identity is not opaque neutral evidence");
        }
        return value;
    }

    private static JsonObject Object(JsonObject value, string name)
        => value[name] as JsonObject ?? throw new InvalidDataException($"{name} must be an object");
    private static JsonObject Object(JsonNode? value)
        => value as JsonObject ?? throw new InvalidDataException("array member must be an object");
    private static JsonArray Array(JsonObject value, string name)
        => value[name] as JsonArray ?? throw new InvalidDataException($"{name} must be an array");
    private static string Text(JsonObject value, string name)
        => value[name]?.GetValue<string>() is { Length: > 0 } result
            ? result : throw new InvalidDataException($"{name} must be nonempty text");
    private static int Integer(JsonObject value, string name)
        => value[name]?.GetValue<int>() ?? throw new InvalidDataException($"{name} must be an integer");
    private static int Integer(JsonArray value, int index)
        => value[index]?.GetValue<int>()
            ?? throw new InvalidDataException("evaluation range must contain integers");
    private static decimal DecimalText(JsonObject value, string name)
    {
        var text = Text(value, name);
        if (!decimal.TryParse(text, System.Globalization.NumberStyles.AllowLeadingSign
            | System.Globalization.NumberStyles.AllowDecimalPoint,
            System.Globalization.CultureInfo.InvariantCulture, out var result))
        {
            throw new InvalidDataException($"{name} must be canonical decimal text");
        }
        return result;
    }
    private static decimal Round18(decimal value) => decimal.Round(value, 18, MidpointRounding.ToEven);
    private static string D18(decimal value) => Round18(value)
        .ToString("0.##################", System.Globalization.CultureInfo.InvariantCulture);
}

internal static class DecimalMath
{
    internal static decimal Min(decimal left, decimal right) => left < right ? left : right;
    internal static decimal Max(decimal left, decimal right) => left > right ? left : right;
}
