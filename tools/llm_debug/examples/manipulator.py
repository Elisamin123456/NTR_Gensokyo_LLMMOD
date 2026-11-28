"""Example transform registration for the V1 input processor."""


def register(processor):
    def annotate(envelope):
        return {
            "processed_input": envelope["processed_input"],
            "metadata": {**envelope["metadata"], "speaker_intent": "conversation",
                         "context_entity": envelope["snapshot"]["entity_id"]},
        }
    processor.register("annotate", annotate)


# To enable, add {"op": "custom", "name": "annotate"} to the profile steps.
